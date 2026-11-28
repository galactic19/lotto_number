"""Build the static site from src/ and the draw history in data/all.json.

Outputs:
    _site/                 everything GitHub Pages serves (pages, assets, og.png, sitemap.xml)
    .cache/artifact.html   the home page as one self-contained fragment for the claude.ai artifact

Usage:
    python3 scripts/build.py            # build from the local data file
    python3 scripts/build.py --update   # download the latest history first
    python3 -m http.server -d _site     # preview at http://localhost:8000/
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import re
import shutil
import string
import urllib.request
from collections import Counter
from datetime import date, timedelta
from functools import cached_property
from math import comb
from dataclasses import dataclass, field
from itertools import groupby
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from analysis import PatternAnalysis
from insights import Insights

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
TEMPLATES = SRC / "templates"
JS_DIR = SRC / "js"
BASE_CSS = SRC / "base.css"
RULES_FILE = SRC / "rules.json"
DATA_URL = "https://smok95.github.io/lotto/results/all.json"
DATA_FILE = ROOT / "data" / "all.json"
OUT = ROOT / "_site"
CACHE = ROOT / ".cache"
ARTIFACT_FILE = CACHE / "artifact.html"
ASSETS = "assets/"

FONT_FAMILY = "Pretendard"
FONT_WEIGHT_RANGE = "45 920"
FONT_URL = "https://cdn.jsdelivr.net/npm/pretendard@1.3.9/dist/web/variable/woff2/PretendardVariable.woff2"
FONT_CACHE = CACHE / "PretendardVariable.woff2"
FONT_FILE = "pretendard.woff2"


@dataclass(frozen=True)
class Site:
    domain: str = "lottelab.app"          # custom domain; GitHub Pages serves it at the root over HTTPS
    name: str = "로또 연구소"
    locale: str = "ko_KR"
    lang: str = "ko"
    og_image: str = "og.png"
    og_size: tuple[int, int] = (1200, 630)
    favicon: str = "favicon.ico"                     # Google fetches /favicon.ico for the search-result icon
    favicon_sizes: tuple[int, ...] = (48, 32, 16)   # Google wants a multiple of 48px; browsers pick the smaller ones
    theme_key: str = "lotto-lab-theme"
    email: str = "support@lottelab.app"
    official_url: str = "https://www.dhlottery.co.kr/"
    naver_verification: str = "c1b5cc5bb9bafa04f4103ab450372ecf8299d375"
    privacy_effective: str = "2026-11-05"     # 개인정보 처리방침 시행일

    @property
    def adsense_client(self) -> str:
        """Single source: SITE.ads.adsenseClient in common.js."""
        return TOKENS.js_string("adsenseClient")

    @property
    def verifications(self) -> tuple[tuple[str, str], ...]:
        """Ownership meta tags {name: content}; empty values are skipped by the layout."""
        return (("naver-site-verification", self.naver_verification),
                ("google-adsense-account", self.adsense_client))

    @property
    def url(self) -> str:
        return f"https://{self.domain}/"

    def absolute(self, path: str = "") -> str:
        return self.url + path

    def title(self, text: str) -> str:
        return f"{text} | {self.name}"


@dataclass(frozen=True)
class NavItem:
    key: str
    label: str
    path: str
    short: str = ""          # phone label; falls back to label


SITE = Site()
NAV = [
    NavItem("home", "번호 생성", ""),
    NavItem("draws", "회차별 당첨번호", "draws/", "당첨번호"),
    NavItem("patterns", "패턴 분석", "patterns/"),
    NavItem("calculator", "실수령액 계산기", "calculator/", "실수령액"),
    NavItem("check", "내 번호 확인", "check/", "내 번호"),
    NavItem("pension", "연금복권720+", "pension/", "연금복권"),
    NavItem("gift", "증여세 계산기", "gift-tax/", "증여세"),
    NavItem("deposit", "예금 이자 계산기", "deposit/", "예금 이자"),
    NavItem("loan", "대출 상환 계산기", "loan/", "대출 상환"),
    NavItem("guide", "분석 글", "guide/"),
]
NAV_PATH = {item.key: item.path for item in NAV}
NAV_BLURBS = {
    "home": "지난 당첨번호를 분석한 여러 방법으로 로또 번호를 뽑아 드려요.",
    "draws": "1회부터 모든 회차의 당첨번호, 등수별 당첨금, 실수령액을 볼 수 있어요.",
    "patterns": "자주 나오는 번호 같은 규칙이 정말 통하는지 실제 기록으로 시험한 결과예요.",
    "calculator": "당첨금을 넣으면 세금과 실제로 받는 돈을 계산해요.",
    "check": "내 번호로 1회부터 매주 샀다면 몇 번 당첨됐을지 알려 드려요.",
    "pension": "연금복권720+ 번호를 뽑고 등수별 당첨금을 확인해요.",
    "loan": "당첨금으로 대출을 미리 갚으면 이자가 얼마나 줄고, 예금과 비교해 무엇이 나은지 계산해요.",
    "deposit": "당첨금을 예금에 넣으면 한 달, 1년에 세금 떼고 이자가 얼마인지 계산해요.",
    "gift": "당첨금을 가족에게 나눠 줄 때 내야 하는 증여세를 관계별 공제까지 넣어 계산해요.",
    "guide": "1회부터의 기록으로 자동과 수동, 역대 당첨금, 이월 같은 주제를 깊게 분석한 글이에요.",
}
YEARS_PATH = f"{NAV_PATH['draws']}years/"
ABOUT_PATH = "about/"
PRIVACY_PATH = "privacy/"
ADS_TXT_GOOGLE = "google.com, {pub}, DIRECT, f08c47fec0942fa0"   # Google's published ads.txt line
DRAW_INTERVAL_DAYS = 7     # 6/45 is drawn every Saturday
# Which analysis articles (or menu pages) each page points readers to — the internal-link map in one place.
RELATED = {
    "home": ["how-to-claim", "tax-guide", "lotto-vs-pension", "auto-vs-manual", "top-prizes", "most-winners"],
    "draws": ["top-prizes", "most-winners", "carryovers"],
    "patterns": ["longest-gaps", "most-winners", "auto-vs-manual"],
    "calculator": ["gift", "deposit", "loan", "tax-guide"],
    "gift": ["how-to-claim", "tax-guide", "deposit"],
    "deposit": ["loan", "calculator", "gift"],
    "loan": ["deposit", "calculator", "gift"],
    "check": ["auto-vs-manual", "most-winners", "patterns"],
    "pension": ["lotto-vs-pension", "tax-guide", "calculator"],
    "draw": ["top-prizes", "most-winners", "longest-gaps"],
}
ROWS_PER_AD = 15          # draws-list tables get a banner after every this many rows


# ───────── Shared source values (read from src so CSS/JS stay the single source of truth) ─────────
class SourceTokens:
    def __init__(self):
        self.css = BASE_CSS.read_text(encoding="utf-8")
        self.common_js = (JS_DIR / "common.js").read_text(encoding="utf-8")

    def color(self, name: str) -> str:
        match = re.search(rf"--{re.escape(name)}:\s*(#[0-9a-fA-F]{{3,8}})", self.css)
        if not match:
            raise ValueError(f"CSS token --{name} not found in base.css")
        return match.group(1)

    def js_number(self, key: str) -> int:
        return int(re.search(rf"\b{key}:\s*(\d+)", self.common_js).group(1))

    def js_string(self, key: str) -> str:
        return re.search(rf'\b{key}:\s*"([^"]*)"', self.common_js).group(1)

    @property
    def ball_groups(self) -> list[int]:
        match = re.search(r"ballGroups:\s*\[([\d,\s]+)\]", self.common_js)
        return [int(x) for x in match.group(1).split(",")]

    def ball_band(self, n: int) -> int:
        return next(i for i, upper in enumerate(self.ball_groups) if n <= upper) + 1

    def strategy_count(self) -> int:
        return len(re.findall(r"class \w+ extends Strategy\b", (JS_DIR / "home.js").read_text(encoding="utf-8")))


TOKENS = SourceTokens()
MAX_NUMBER = TOKENS.js_number("maxNumber")
PICK_COUNT = TOKENS.js_number("pickCount")
RULES = json.loads(RULES_FILE.read_text(encoding="utf-8"))


# ───────── Tax (mirrors Tax.compute in common.js) ─────────
@dataclass(frozen=True)
class TaxResult:
    prize: int
    tax: int
    net: int


def compute_tax(prize: int, deduct_ticket: bool = True) -> TaxResult:
    rules = RULES["tax"]
    if prize <= rules["taxFreeLimit"]:
        return TaxResult(prize, 0, prize)
    taxable = max(0, prize - (rules["ticketPrice"] if deduct_ticket else 0))
    tax, floor = 0, 0
    for bracket in rules["brackets"]:
        upper = bracket["upTo"] if bracket["upTo"] is not None else taxable
        base = max(0, min(taxable, upper) - floor)
        tax += int(base * bracket["rate"])
        floor = upper
    return TaxResult(prize, tax, prize - tax)


# ───────── Gift tax (mirrors GiftTax.compute in gift.js; rules in rules.json "gift") ─────────
@dataclass(frozen=True)
class GiftResult:
    amount: int
    deduction: int
    base: int
    tax: int
    net: int


def gift_bracket_tax(base: int) -> float:
    for b in RULES["gift"]["brackets"]:
        if b["upTo"] is None or base <= b["upTo"]:
            return max(0.0, base * b["rate"] - b["progressive"])
    return 0.0


def gift_tax(amount: int, relation: str, prior: int = 0, marriage: bool = False, on_time: bool = True) -> GiftResult:
    g = RULES["gift"]
    rel = next(r for r in g["relations"] if r["key"] == relation)
    deduction = rel["deduction"] + (min(g["marriageBirth"]["limit"], amount) if marriage and rel.get("marriageBirth") else 0)
    base = max(0, amount + prior - deduction)
    tax = gift_bracket_tax(base) - gift_bracket_tax(max(0, prior - deduction))
    if rel.get("skipGeneration"):
        skip = g["skipGeneration"]
        tax *= 1 + (skip["minorRate"] if rel.get("minor") and amount > skip["minorOver"] else skip["rate"])
    if on_time:
        tax *= 1 - g["filingCredit"]
    tax = int(tax)
    return GiftResult(amount, deduction, base, tax, amount - tax)


# ───────── Deposit interest (mirrors Deposit.compute in deposit.js; rules in rules.json "deposit") ─────────
@dataclass(frozen=True)
class DepositResult:
    interest: int
    tax: int
    net: int
    monthly_net: int
    annual_interest: int


def deposit_interest(principal: int, rate: float, months: int, method: str = "simple") -> DepositResult:
    d = RULES["deposit"]
    if method == "monthly":
        interest = principal * ((1 + rate / 12) ** months - 1)
    else:
        interest = principal * rate * months / 12
    tax = int(interest * d["interestTax"])
    interest = int(interest)
    return DepositResult(interest, tax, interest - tax, (interest - tax) // months, int(interest * 12 / months))


# ───────── Loan prepayment (mirrors Loan in loan.js; rules in rules.json "loan") ─────────
@dataclass(frozen=True)
class Schedule:
    months: int
    interest: float
    first_payment: float


def annuity_payment(balance: float, rate_month: float, months: int) -> float:
    if rate_month == 0:
        return balance / months
    return balance * rate_month / (1 - (1 + rate_month) ** -months)


def simulate_loan(balance: float, rate_month: float, method: str, payment: float = 0, principal_part: float = 0) -> Schedule:
    """Month-by-month payoff. Annuity uses a fixed `payment`; equal-principal pays a fixed `principal_part` plus interest."""
    months, total, first = 0, 0.0, 0.0
    while balance > 0.5 and months < RULES["loan"]["maxMonths"]:
        interest = balance * rate_month
        principal = (payment - interest) if method == "annuity" else principal_part
        principal = min(principal, balance)
        if months == 0:
            first = principal + interest
        balance -= principal
        total += interest
        months += 1
    return Schedule(months, total, first)


def loan_plan(balance: int, rate: float, months: int, method: str, prepay: int = 0, keep: str = "term") -> Schedule:
    """Schedule after prepaying `prepay` now. keep="term": same end date, smaller payments; keep="payment": same payment, ends sooner."""
    r = rate / 12
    rest = max(0, balance - prepay)
    if method == "annuity":
        payment = annuity_payment(rest if keep == "term" else balance, r, months) if rest else 0
        return simulate_loan(rest, r, method, payment=payment)
    part = (rest if keep == "term" else balance) / months
    return simulate_loan(rest, r, method, principal_part=part)


def prepay_fee(prepay: int, fee_rate: float, elapsed_months: int) -> int:
    window = RULES["loan"]["feeWindowMonths"]
    return int(prepay * fee_rate * max(0, window - elapsed_months) / window)


# ───────── Data ─────────
@dataclass(frozen=True)
class Division:
    prize: int
    winners: int


@dataclass(frozen=True)
class Draw:
    no: int
    numbers: list[int]
    bonus: int
    date: str
    divisions: list[Division]
    sales: int
    auto: int | None
    manual: int | None
    combo: dict                     # 1등 purchase types as published: {"auto": n, "manual": n, "semi_auto": n}

    @classmethod
    def from_raw(cls, raw: dict) -> "Draw":
        numbers = sorted(raw["numbers"])
        if len(numbers) != PICK_COUNT:
            raise ValueError(f"Draw {raw['draw_no']} has {len(numbers)} numbers")
        divisions = [Division(d.get("prize", 0), d.get("winners", 0)) for d in raw.get("divisions", [])]
        combo = raw.get("winners_combination") or {}
        return cls(raw["draw_no"], numbers, raw["bonus_no"], raw["date"][:10], divisions,
                   raw.get("total_sales_amount") or 0, combo.get("auto"), combo.get("manual"), combo)

    @property
    def first(self) -> Division:
        return self.divisions[0] if self.divisions else Division(0, 0)

    def payload(self) -> dict:
        return {"no": self.no, "numbers": self.numbers, "bonus": self.bonus, "date": self.date,
                "prizes": [d.prize for d in self.divisions]}


def download(url: str, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url, timeout=120) as res:
        path.write_bytes(res.read())


class DrawRepository:
    def __init__(self, path: Path, url: str):
        self.path, self.url = path, url

    def update(self) -> None:
        download(self.url, self.path)

    def load(self) -> list[Draw]:
        draws = [Draw.from_raw(r) for r in json.loads(self.path.read_text(encoding="utf-8"))]
        return sorted(draws, key=lambda d: d.no)


@dataclass(frozen=True)
class NumberRow:
    n: int
    count: int
    gap: int | None


@dataclass(frozen=True)
class DrawStats:
    total: int
    odd: int
    even: int
    low: int
    high: int
    run_text: str
    numbers: list[NumberRow]
    half: int = (MAX_NUMBER + 1) // 2
    max: int = MAX_NUMBER


def longest_run(numbers: list[int]) -> int:
    best = run = 1
    for a, b in zip(numbers, numbers[1:]):
        run = run + 1 if b == a + 1 else 1
        best = max(best, run)
    return best


def draw_stats(draws: list[Draw]) -> dict[int, DrawStats]:
    """Per-draw pattern stats plus each number's running count and gap, computed in one pass."""
    counts: Counter[int] = Counter()
    last_seen: dict[int, int] = {}
    half = (MAX_NUMBER + 1) // 2
    result = {}
    for d in draws:
        rows = []
        for n in d.numbers:
            counts[n] += 1
            rows.append(NumberRow(n, counts[n], d.no - last_seen[n] if n in last_seen else None))
            last_seen[n] = d.no
        odd = sum(n % 2 for n in d.numbers)
        low = sum(n <= half for n in d.numbers)
        run = longest_run(d.numbers)
        result[d.no] = DrawStats(sum(d.numbers), odd, PICK_COUNT - odd, low, PICK_COUNT - low,
                                 f"{run}개 이어짐" if run > 1 else "없음", rows)
    return result


@dataclass(frozen=True)
class Summary:
    """Facts about the history that pages, meta tags and the preview image share."""
    latest: Draw
    total: int
    hot: list[int]
    strategy_count: int

    @classmethod
    def of(cls, draws: list[Draw]) -> "Summary":
        counts = Counter(n for d in draws for n in d.numbers)
        hot = sorted(n for n, _ in counts.most_common(PICK_COUNT))
        return cls(draws[-1], len(draws), hot, TOKENS.strategy_count())

    @staticmethod
    def join(numbers: list[int]) -> str:
        return ", ".join(map(str, numbers))

    @property
    def latest_text(self) -> str:
        d = self.latest
        return f"{d.no}회 당첨번호: {self.join(d.numbers)} + 보너스 {d.bonus}"

    @property
    def description(self) -> str:
        return (f"로또 6/45 당첨번호 {self.total:,}회치를 분석해서 자주 나온 번호, 오래 안 나온 번호 등 "
                f"{self.strategy_count}가지 방법으로 번호를 뽑아 드려요. 지난 회차로 직접 시험한 결과도 함께 보여 드려요. "
                f"최신 {self.latest_text}.")

    @property
    def sentence(self) -> str:
        return (f"최신 {self.latest.no}회({date_ko(self.latest.date)}) 당첨번호는 {self.join(self.latest.numbers)}이고 "
                f"보너스 번호는 {self.latest.bonus}번이에요. 1회부터 {self.latest.no}회까지 가장 많이 나온 번호는 "
                f"{self.join(self.hot)}번이에요.")


def date_ko(iso: str) -> str:
    y, m, d = iso.split("-")
    return f"{y}년 {int(m)}월 {int(d)}일"


WEEKDAYS_KO = "월화수목금토일"


def next_draw_date(iso: str) -> str:
    """The draw after `iso`, with its weekday: 2026년 11월 7일 토요일."""
    nxt = date.fromisoformat(iso) + timedelta(days=DRAW_INTERVAL_DAYS)
    return f"{date_ko(nxt.isoformat())} {WEEKDAYS_KO[nxt.weekday()]}요일"


def date_dot(iso: str) -> str:
    """Compact date for tables and labels: 2026.10.31."""
    return iso.replace("-", ".")


HANGUL_START, HANGUL_COUNT, JONG_COUNT = 0xAC00, 11172, 28


def josa(word: str, pair: str) -> str:
    """Attach the right particle: josa("초과분", "은/는") -> "초과분은". pair is "with-batchim/without"."""
    with_final, without_final = pair.split("/")
    code = ord(word[-1]) - HANGUL_START
    has_final = 0 <= code < HANGUL_COUNT and code % JONG_COUNT != 0
    return word + (with_final if has_final else without_final)


def draw_path(draw: Draw) -> str:
    return f"{NAV_PATH['draws']}{draw.no}/"


def won(n: int) -> str:
    return f"{n:,}원"


MAN, EOK = 10 ** 4, 10 ** 8


def won_eok(n: int) -> str:
    """Large amounts in 억 원 so stat tiles stay on one line."""
    return f"{n / EOK:,.0f}억 원"


def won_man(n: int) -> str:
    """억·만 units (e.g. 1억 1,670만 원) for amounts where whole 억 would hide the difference."""
    eok, man = divmod(round(n / MAN), EOK // MAN)
    parts = [f"{v:,}{unit}" for v, unit in ((eok, "억"), (man, "만")) if v]
    return f"{' '.join(parts)} 원" if parts else won(n)


def years_months(months: int) -> str:
    years, rest = divmod(months, 12)
    return " ".join(f"{v}{unit}" for v, unit in ((years, "년"), (rest, "개월")) if v) or "0개월"


# ───────── Pages ─────────
@dataclass
class Page:
    path: str
    template: str
    nav: str
    title: str
    description: str
    scripts: list[str] = field(default_factory=list)
    context: dict = field(default_factory=dict)
    schema_type: str = "WebPage"
    lastmod: str = ""
    output: str = "index.html"     # file written under `path`
    indexable: bool = True         # False: noindex, kept out of the sitemap and llms.txt

    @property
    def url(self) -> str:
        return SITE.absolute(self.path)

    @property
    def root(self) -> str:
        # The 404 page is served at any depth, so it must link from the domain root.
        return "/" if not self.indexable else "../" * self.path.count("/")

    def breadcrumbs(self) -> list[tuple[str, str]]:
        trail = [(SITE.name, SITE.url)]
        nav = next((n for n in NAV if n.key == self.nav and n.path), None)
        if nav:
            trail.append((nav.label, SITE.absolute(nav.path)))
        if self.path and (not nav or self.path != nav.path):
            trail.append((self.title.split(" | ")[0], self.url))
        return trail

    @property
    def json_ld(self) -> list[dict]:
        main = {"@context": "https://schema.org", "@type": self.schema_type, "name": self.title.split(" | ")[0],
                "url": self.url, "description": self.description, "inLanguage": SITE.lang}
        if self.schema_type == "Article":
            main |= {"headline": main["name"], "author": {"@type": "Organization", "name": SITE.name, "url": SITE.url},
                     "image": SITE.absolute(SITE.og_image)}
        if self.schema_type == "WebApplication":
            main |= {"applicationCategory": "UtilitiesApplication", "operatingSystem": "Any", "isAccessibleForFree": True,
                     "offers": {"@type": "Offer", "price": "0", "priceCurrency": "KRW"}}
        if self.lastmod:
            main["dateModified"] = self.lastmod
        main["publisher"] = {"@type": "Organization", "name": SITE.name, "url": SITE.url, "email": SITE.email}
        blocks = [main]
        crumbs = self.breadcrumbs()
        if len(crumbs) > 1:
            blocks.append({"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
                {"@type": "ListItem", "position": i + 1, "name": name, "item": url} for i, (name, url) in enumerate(crumbs)]})
        return blocks


class SitePages:
    """Builds every Page from the draw history."""

    def __init__(self, draws: list[Draw], summary: Summary):
        self.draws, self.summary = draws, summary
        self.latest_date = summary.latest.date

    @cached_property
    def report(self):
        """Pattern analysis shared by the home summary, the FAQ and the /patterns/ page."""
        return PatternAnalysis([d.numbers for d in self.draws], MAX_NUMBER, PICK_COUNT).run()

    @cached_property
    def insights(self) -> Insights:
        return Insights(self.draws, draw_path, date_ko, compute_tax, RULES)

    @cached_property
    def links(self) -> dict[str, tuple[str, str]]:
        """key -> (title, path) for every article and menu page, so templates can link by key."""
        out = {a.slug: (a.title, f"{NAV_PATH['guide']}{a.slug}/") for a in self.insights.articles()}
        return out | {n.key: (n.label, n.path) for n in NAV}

    def related(self, page_key: str) -> list[tuple[str, str]]:
        return [self.links[k] for k in RELATED.get(page_key, []) if k in self.links]

    def guide_pages(self) -> list[Page]:
        articles = self.insights.articles()
        by_slug = {a.slug: a for a in articles}
        links = self.links
        pages = [Page(f"{NAV_PATH['guide']}{a.slug}/", "article.html", "guide", SITE.title(a.title), a.description,
                      ["common.js"], {"a": a, "related": [links[k] for k in a.related if k in links]},
                      "Article", self.latest_date) for a in articles]
        index = Page(NAV_PATH["guide"], "guide.html", "guide", SITE.title("로또 분석 글 모음"),
                     f"1회부터 {self.summary.latest.no}회까지의 기록으로 쓴 로또 분석 글이에요. "
                     + ", ".join(a.title for a in articles[:3]) + " 등을 다뤄요.",
                     ["common.js"], {"articles": articles}, "CollectionPage", self.latest_date)
        assert len(by_slug) == len(articles), "article slugs must be unique"
        return [index, *pages]

    def all(self) -> list[Page]:
        pages = [self.home(), *self.year_pages(), *self.draw_pages(), self.patterns(), *self.guide_pages(), self.calculator(), self.gift(), self.deposit(), self.loan(),
                self.check(), self.pension(), self.about(), self.privacy(), self.not_found()]
        for page in pages:
            key = "draw" if page.template == "draw.html" else page.nav
            if page.template != "article.html" and page.indexable:
                page.context.setdefault("related_links", self.related(key))
        return pages

    def not_found(self) -> Page:
        return Page("", "404.html", "", SITE.title("페이지를 찾을 수 없어요"),
                    "주소가 바뀌었거나 없는 페이지예요. 아래 메뉴에서 원하는 페이지로 이동하세요.",
                    ["common.js"], {"nav_blurbs": NAV_BLURBS}, output="404.html", indexable=False)

    def home_faq(self) -> list[tuple[str, str]]:
        r, test_n = self.report, self.report.test_span[1] - self.report.test_span[0] + 1
        top = r.counts[:PICK_COUNT]
        return [
            ("가장 많이 나온 로또 번호는 무엇인가요?",
             f"1회부터 {r.draws}회까지 가장 많이 나온 번호는 "
             + ", ".join(f"{n}번({c}회)" for n, c in top) + "이에요. 다만 이 정도 차이는 우연으로도 흔히 생겨요."),
            ("로또 1등 당첨 확률은 얼마인가요?",
             f"로또 1등 확률은 1/{comb(MAX_NUMBER, PICK_COUNT):,}이에요. {MAX_NUMBER}개 숫자 중 {PICK_COUNT}개를 고르는 "
             "모든 조합의 수라서, 어떤 번호를 골라도 확률은 같아요."),
            ("번호 생성기를 쓰면 당첨 확률이 올라가나요?",
             f"아니요. 지난 기록에서 가장 잘 맞던 방법도 최근 {test_n}회에서는 평균 {r.best.test:.2f}개를 맞혀, "
             f"아무렇게나 고른 것({r.chance:.2f}개)과 차이가 없었어요. 재미로 즐기는 도구예요."),
        ]

    def draw_faq(self, d: "Draw", is_latest: bool) -> list[tuple[str, str]]:
        first, tax = d.first, compute_tax(d.first.prize)
        items = [(f"로또 {d.no}회 당첨번호는 무엇인가요?",
                  f"로또 {d.no}회({date_ko(d.date)}) 당첨번호는 {Summary.join(d.numbers)}이고, 보너스 번호는 {d.bonus}번이에요.")]
        items.append((f"로또 {d.no}회 1등 당첨금과 실수령액은 얼마인가요?",
                      f"로또 {d.no}회 1등은 {first.winners}명이고, 1인당 당첨금은 {won(first.prize)}이에요. "
                      f"세금 {won(tax.tax)}을 떼면 실제로 받는 돈은 {won(tax.net)}이에요."
                      if first.winners else
                      f"로또 {d.no}회는 1등 당첨자가 없어서, 1등 당첨금이 다음 회차로 넘어갔어요."))
        if len(d.divisions) > 1 and d.divisions[1].winners:
            second = d.divisions[1]
            items.append((f"로또 {d.no}회 2등 당첨금은 얼마인가요?",
                          f"로또 {d.no}회 2등은 {second.winners:,}명이고, 1인당 {won(second.prize)}을 받아요."))
        if is_latest:
            items.append(("다음 로또 추첨은 언제인가요?",
                          f"다음 회차인 {d.no + 1}회 추첨은 {next_draw_date(d.date)} 저녁이에요. "
                          "결과는 추첨 다음 날 오전에 이 사이트에 자동으로 올라와요."))
        return items

    def calculator_faq(self, record: "Draw") -> list[tuple[str, str]]:
        rules, latest = RULES["tax"], self.summary.latest
        brackets = ", ".join(f"{josa(b['range'], '은/는')} {round(b['rate'] * 100)}%" for b in rules["brackets"])
        details = ", ".join(f"{round(b['rate'] * 100)}%는 {b['detail'].replace(' + ', '와 ')}를" for b in rules["brackets"])
        latest_tax, record_tax = compute_tax(latest.first.prize), compute_tax(record.first.prize)
        return [
            ("로또 당첨금은 얼마부터 세금을 내나요?",
             f"당첨금이 {won(rules['taxFreeLimit'])}을 넘으면 세금을 내요. 그 이하는 세금이 없어서 4등과 5등은 보통 그대로 다 받아요."),
            ("로또 1등 세금은 몇 %인가요?", f"{brackets}예요. {details} 합친 비율이에요."),
            (f"이번 주 로또 {latest.no}회 1등 실수령액은 얼마인가요?",
             f"{latest.no}회 1등 당첨금 {won(latest.first.prize)}에서 세금 {won(latest_tax.tax)}을 떼면 {won(latest_tax.net)}을 받아요."),
            ("역대 가장 큰 로또 1등 당첨금은 얼마인가요?",
             f"{record.no}회({date_ko(record.date)})의 {won(record.first.prize)}이에요. 세금을 떼면 {won(record_tax.net)}이에요."),
        ]

    def privacy(self) -> Page:
        return Page(PRIVACY_PATH, "privacy.html", "privacy", SITE.title("개인정보 처리방침"),
                    f"{SITE.name}는 방문자의 개인정보를 직접 모으지 않아요. 광고 쿠키, 브라우저 저장소, 호스팅 서버 기록을 어떻게 다루는지 안내해요.",
                    ["common.js"], {}, "WebPage", SITE.privacy_effective)

    def about(self) -> Page:
        latest = self.summary.latest
        return Page(ABOUT_PATH, "about.html", "about", SITE.title("로또 연구소 소개"),
                    f"{SITE.name}는 동행복권이 공개한 로또 6/45 당첨번호 {self.summary.total:,}회치를 정리하고 분석하는 사이트예요. "
                    "데이터 출처, 업데이트 주기, 번호 생성 방식, 광고 안내, 문의처를 소개해요.",
                    ["common.js"], {"report": self.report, "nav_blurbs": NAV_BLURBS}, "AboutPage", latest.date)

    def home(self) -> Page:
        return Page("", "home.html", "home", SITE.title("로또 번호 생성기 · 당첨번호 분석으로 고르는 로또 번호 추천"),
                    self.summary.description, ["common.js", "home.js"],
                    {"draws_payload": [d.payload() for d in self.draws], "faq": self.home_faq(), "report": self.report},
                    "WebApplication", self.latest_date)

    @staticmethod
    def year_highlight(draws: list["Draw"]) -> str:
        """One fact that makes each year's description different."""
        best = max(draws, key=lambda d: d.first.prize)
        empty = [d for d in draws if not d.first.winners]
        text = f"그해 1등 최고 당첨금은 {best.no}회의 {won_eok(best.first.prize)}이에요."
        return text + (f" 1등이 안 나온 회차가 {len(empty)}번 있었어요." if empty else "")

    def year_pages(self) -> list[Page]:
        """One list page per year (newest first). The latest year lives at /draws/ so the index stays short."""
        years = [(year, list(group)) for year, group in groupby(reversed(self.draws), key=lambda d: d.date[:4])]
        links = [{"year": year, "path": NAV_PATH["draws"] if i == 0 else f"{YEARS_PATH}{year}/"} for i, (year, _) in enumerate(years)]
        latest = self.summary.latest
        pages = []
        for i, (year, draws) in enumerate(years):
            first, last = draws[-1], draws[0]
            is_index = i == 0
            title = (f"이번 주 로또 당첨번호 {latest.no}회 · 회차별 당첨번호 전체 조회" if is_index
                     else f"{year}년 로또 당첨번호 ({first.no}~{last.no}회)")
            description = (f"이번 주 로또 {latest.no}회({date_ko(latest.date)}) 당첨번호는 {Summary.join(latest.numbers)}이고 "
                           f"보너스 번호는 {latest.bonus}번이에요. 1회부터 모든 회차의 당첨번호와 1등 당첨금을 연도별로 찾아볼 수 있어요."
                           if is_index else
                           f"{year}년 로또 {first.no}회부터 {last.no}회까지의 당첨번호, 1등 당첨금, 당첨자 수를 모았어요. "
                           + self.year_highlight(draws))
            chunks = [draws[k:k + ROWS_PER_AD] for k in range(0, len(draws), ROWS_PER_AD)]
            pages.append(Page(links[i]["path"], "draws.html", "draws", SITE.title(title), description, ["common.js"],
                              {"year": year, "chunks": chunks, "year_links": links, "heading": title, "index_path": NAV_PATH["draws"],
                               "is_index": is_index, "latest": latest, "latest_tax": compute_tax(latest.first.prize),
                               "newer": links[i - 1] if i else None, "older": links[i + 1] if i + 1 < len(links) else None},
                              "CollectionPage", last.date))
        return pages

    def draw_pages(self) -> list[Page]:
        stats = draw_stats(self.draws)
        pages = []
        for i, d in enumerate(self.draws):
            first = d.first
            first_tax = compute_tax(first.prize)
            ranks = [{**rule, "prize": div.prize, "winners": div.winners}
                     for rule, div in zip(RULES["ranks"], d.divisions)]
            prize_text = (f"1등은 {first.winners}명이고 1인당 {won(first.prize)}(실수령 {won(first_tax.net)})을 받아요"
                          if first.winners else "1등 당첨자가 없어서 당첨금이 다음 회차로 넘어갔어요")
            pages.append(Page(
                draw_path(d), "draw.html", "draws",
                SITE.title(f"로또 {d.no}회 당첨번호 ({date_dot(d.date)})"),
                f"로또 {d.no}회({date_ko(d.date)}) 당첨번호는 {Summary.join(d.numbers)}이고 보너스 번호는 {d.bonus}번이에요. "
                f"{prize_text}. 등수별 당첨금과 번호 분석도 볼 수 있어요.",
                ["common.js"],
                {"d": d, "first": first, "first_tax": first_tax, "ranks": ranks, "stats": stats[d.no],
                 "prev": self.draws[i - 1] if i else None, "next": self.draws[i + 1] if i + 1 < len(self.draws) else None,
                 "faq": self.draw_faq(d, i + 1 == len(self.draws)), "summary_lines": self.insights.draw_summary(d)},
                "WebPage", d.date))
        return pages

    def patterns(self) -> Page:
        report = self.report
        best = report.best
        return Page(NAV_PATH["patterns"], "patterns.html", "patterns",
                    SITE.title("로또 패턴 분석 · 당첨번호에 규칙이 있을까?"),
                    f"자주 나오는 번호, 오래 안 나온 번호, 지난주 번호 등 로또 규칙 {len(report.rules)}가지를 1~{report.draws}회 "
                    f"실제 기록으로 시험했어요. 가장 잘 맞던 규칙도 최근 회차에서는 평균 {best.test:.2f}개를 맞혀, "
                    f"아무렇게나 고른 것({report.chance:.2f}개)과 차이가 없었어요.",
                    ["common.js"], {"r": report}, "WebPage", self.latest_date)

    def gift(self) -> Page:
        g, latest = RULES["gift"], self.summary.latest
        pot = compute_tax(latest.first.prize).net
        scenarios = [("배우자", "spouse", 6 * EOK), ("성인 자녀", "child", EOK), ("성인 자녀", "child", 3 * EOK),
                     ("미성년 자녀", "childMinor", EOK), ("성인 손주", "grandchild", EOK), ("형제자매", "relative", EOK)]
        examples = [{"to": who, "result": gift_tax(amount, key)} for who, key, amount in scenarios]
        child, child3 = examples[1]["result"], examples[2]["result"]
        presets = [{"label": f"{latest.no}회 1등 실수령액", "value": pot}, {"label": "1억 원", "value": EOK},
                   {"label": "3억 원", "value": 3 * EOK}, {"label": "6억 원", "value": 6 * EOK}]
        faq = [
            ("로또 당첨금을 가족에게 주면 증여세를 내야 하나요?",
             f"네. 당첨금을 받은 뒤 가족에게 주면 받는 사람이 증여세를 내요. 다만 관계별로 {g['periodYears']}년 동안 합쳐서 "
             f"일정 금액까지는 세금이 없어요. 배우자는 {won(g['relations'][0]['deduction'])}, 성인 자녀는 {won(g['relations'][1]['deduction'])}까지예요."),
            ("성인 자녀에게 1억 원을 주면 증여세는 얼마인가요?",
             f"공제 {won(child.deduction)}을 빼고 남은 {won(child.base)}에 10%가 붙고, 기한 안에 신고해 3%를 깎으면 "
             f"{won(child.tax)}이에요. 자녀는 {won(child.net)}을 받아요."),
            ("증여세는 언제까지 신고해야 하나요?",
             f"{g['filingDeadline']} 안에 신고하면 세금의 {round(g['filingCredit'] * 100)}%를 깎아 줘요. 늦으면 깎아 주지 않고 가산세가 붙을 수 있어요."),
            ("결혼하는 자녀에게 주면 더 많이 공제받나요?",
             f"네. {g['marriageBirth']['rule']}를 받을 수 있어요. 성인 자녀라면 기본 공제와 합쳐 "
             f"{won(g['relations'][1]['deduction'] + g['marriageBirth']['limit'])}까지 세금 없이 받을 수 있어요."),
        ]
        return Page(NAV_PATH["gift"], "gift.html", "gift", SITE.title("로또 당첨금 증여세 계산기 · 가족에게 얼마까지 세금 없이 줄까"),
                    f"로또 당첨금을 배우자, 자녀, 손주에게 나눠 줄 때 증여세를 계산해요. 배우자는 {won(g['relations'][0]['deduction'])}, "
                    f"성인 자녀는 {won(g['relations'][1]['deduction'])}까지 세금이 없고, 성인 자녀에게 3억 원을 주면 증여세는 {won(child3.tax)}이에요.",
                    ["common.js", "gift.js"], {"examples": examples, "presets": presets, "faq": faq, "pot": pot},
                    "WebApplication", self.latest_date)

    def deposit(self) -> Page:
        d, latest = RULES["deposit"], self.summary.latest
        pot = compute_tax(latest.first.prize).net
        year = 12
        rows = [{"rate": r, "result": deposit_interest(pot, r, year)} for r in d["sampleRates"]]
        base = deposit_interest(pot, d["defaultRate"], year)
        banks = -(-pot // d["protectionLimit"])                       # ceiling division
        presets = [{"label": f"{latest.no}회 1등 실수령액", "value": pot}, {"label": "1억 원", "value": EOK},
                   {"label": "5억 원", "value": 5 * EOK}, {"label": "10억 원", "value": 10 * EOK}]
        pct = lambda x: f"{x * 100:g}%"
        faq = [
            (f"로또 1등 실수령액 {won_eok(pot)}을 예금하면 한 달 이자는 얼마인가요?",
             f"연 {pct(d['defaultRate'])} 단리 정기예금에 1년 넣으면, 세금 {pct(d['interestTax'])}를 떼고 한 달 평균 {won(base.monthly_net)}이에요. "
             f"1년 동안 받는 세후 이자는 {won(base.net)}이에요."),
            ("예금 이자에도 세금이 붙나요?",
             f"네. 이자에서 {pct(d['interestTax'])}({d['taxDetail']})를 떼고 줘요. "
             f"{d['comprehensiveRule']}."),
            ("큰돈을 한 은행에 넣어도 안전한가요?",
             f"{d['protectionRule']}. {won_eok(pot)}이라면 금융회사 {banks}곳 이상에 나눠 넣어야 모두 보호받아요."),
            ("단리와 월복리는 얼마나 차이 나나요?",
             f"{won_eok(pot)}을 연 {pct(d['defaultRate'])}로 1년 넣으면, 단리 이자는 {won(base.interest)}, "
             f"월복리 이자는 {won(deposit_interest(pot, d['defaultRate'], year, 'monthly').interest)}이에요. 기간이 길수록 차이가 커져요."),
        ]
        return Page(NAV_PATH["deposit"], "deposit.html", "deposit",
                    SITE.title("로또 당첨금 예금 이자 계산기 · 한 달 이자는 얼마?"),
                    f"로또 당첨금을 정기예금에 넣으면 세후 이자가 얼마인지 계산해요. {latest.no}회 1등 실수령액 {won_eok(pot)}을 "
                    f"연 {pct(d['defaultRate'])}로 1년 넣으면 한 달 평균 {won(base.monthly_net)}이에요. 이자소득세와 예금자보호 한도도 정리했어요.",
                    ["common.js", "deposit.js"],
                    {"rows": rows, "presets": presets, "faq": faq, "pot": pot, "banks": banks, "year": year},
                    "WebApplication", self.latest_date)

    def loan(self) -> Page:
        L, dep, latest = RULES["loan"], RULES["deposit"], self.summary.latest
        balance, rate, months = L["defaultBalance"], L["defaultRate"], L["defaultYears"] * 12
        method = L["methods"][0]["key"]
        before = loan_plan(balance, rate, months, method)
        rows = []
        for share in (1 / 3, 2 / 3, 1):
            pay = round(balance * share)
            term = loan_plan(balance, rate, months, method, pay, "term")
            faster = loan_plan(balance, rate, months, method, pay, "payment")
            rows.append({"prepay": pay, "saved_term": round(before.interest - term.interest),
                         "payment": round(term.first_payment), "saved_fast": round(before.interest - faster.interest),
                         "months_fast": faster.months})
        deposit_after_tax = dep["defaultRate"] * (1 - dep["interestTax"])
        pct = lambda x: f"{x * 100:.2f}".rstrip("0").rstrip(".") + "%"
        full = rows[-1]
        faq = [
            (f"{won_eok(balance)} 주택담보대출을 당첨금으로 모두 갚으면 이자가 얼마나 줄어드나요?",
             f"연 {pct(rate)}, 남은 기간 {L['defaultYears']}년, 원리금균등이라면 앞으로 낼 이자 {won_man(round(before.interest))}을 모두 아낄 수 있어요. "
             f"매달 내던 {won(round(before.first_payment))}도 더 이상 내지 않아요."),
            ("대출을 갚는 게 나을까요, 예금하는 게 나을까요?",
             f"대출 금리와 예금의 세후 금리를 비교하면 돼요. 연 {pct(dep['defaultRate'])} 예금은 세금 {pct(dep['interestTax'])}를 떼면 실제로 연 {pct(deposit_after_tax)}예요. "
             f"대출 금리가 이보다 높으면 갚는 쪽이 이득이에요. 다만 비상금은 남겨 두세요."),
            ("중도상환수수료는 얼마나 나오나요?",
             f"{L['feeRule']}. 수수료율은 {L['feeRange']}이고, 정확한 값은 내 대출 약정서나 은행 앱에서 확인하세요."),
            ("기간을 줄이는 것과 월 상환액을 줄이는 것 중 뭐가 나은가요?",
             f"아끼는 이자는 기간을 줄이는 쪽이 더 커요. 예를 들어 {won_eok(rows[0]['prepay'])}을 갚으면 월 상환액을 줄일 때 이자 {won_man(rows[0]['saved_term'])}, "
             f"기간을 줄일 때 {won_man(rows[0]['saved_fast'])}을 아껴요. 매달 내는 돈이 부담이면 월 상환액을 줄이는 쪽이 편해요."),
        ]
        presets = [{"label": "잔액 전부", "value": balance}, {"label": "1억 원", "value": EOK},
                   {"label": f"{latest.no}회 1등 실수령액", "value": compute_tax(latest.first.prize).net}]
        return Page(NAV_PATH["loan"], "loan.html", "loan", SITE.title("대출 상환 계산기 · 당첨금으로 대출 갚으면 이자가 얼마나 줄까"),
                    f"당첨금으로 주택담보대출을 미리 갚으면 아끼는 이자와 월 상환액, 줄어드는 기간을 계산해요. "
                    f"{won_eok(balance)}을 연 {pct(rate)}로 {L['defaultYears']}년 남았다면 모두 갚을 때 이자 {won_man(round(before.interest))}을 아껴요. 중도상환수수료와 예금 비교도 함께 보여 줘요.",
                    ["common.js", "loan.js"],
                    {"rows": rows, "before": before, "faq": faq, "presets": presets, "deposit_after_tax": deposit_after_tax,
                     "pct": pct, "full": full},
                    "WebApplication", self.latest_date)

    def calculator(self) -> Page:
        latest = self.summary.latest
        record = max(self.draws, key=lambda d: d.first.prize)
        second = latest.divisions[1].prize if len(latest.divisions) > 1 else 0
        presets = [{"label": f"{latest.no}회 1등", "value": latest.first.prize},
                   {"label": f"{latest.no}회 2등", "value": second},
                   {"label": "역대 최고 1등", "value": record.first.prize},
                   {"label": "10억 원", "value": 10 ** 9}, {"label": "3억 원", "value": 3 * 10 ** 8}]
        return Page(NAV_PATH["calculator"], "calculator.html", "calculator",
                    SITE.title("로또 당첨금 실수령액 계산기 · 세금 자동 계산"),
                    f"로또 당첨금을 넣으면 세금과 실수령액을 바로 계산해요. {latest.no}회 1등 당첨금 {won(latest.first.prize)}을 받으면 "
                    f"실제로 {won(compute_tax(latest.first.prize).net)}이 손에 들어와요. 세금은 3억 원까지 22%, 넘는 부분은 33%예요.",
                    ["common.js", "calculator.js"],
                    {"presets": presets, "record": record, "latest_first": latest.first, "faq": self.calculator_faq(record),
                     "latest_first_tax": compute_tax(latest.first.prize)},
                    "WebApplication", self.latest_date)

    def check(self) -> Page:
        latest = self.summary.latest
        return Page(NAV_PATH["check"], "check.html", "check",
                    SITE.title("내 로또 번호 역대 당첨 확인 · 1회부터 몇 등?"),
                    f"번호 6개를 고르면 1회부터 {latest.no}회까지 매주 그 번호로 샀을 때 몇 등에 몇 번 당첨됐을지 "
                    "알려 드려요. 쓴 돈과 받은 돈도 함께 계산해요.",
                    ["common.js", "check.js"],
                    {"draws_payload": [d.payload() for d in self.draws], "max_number": MAX_NUMBER},
                    "WebApplication", self.latest_date)

    def pension(self) -> Page:
        ranks = []
        for r in RULES["pension"]["ranks"]:
            amount = r.get("monthly") or r["lump"]
            text = f"매월 {won(amount)} × {r['months'] // 12}년" if "monthly" in r else won(amount)
            ranks.append({**r, "amount_text": text, "net": compute_tax(amount, deduct_ticket=False).net})
        first = RULES["pension"]["ranks"][0]
        return Page(NAV_PATH["pension"], "pension.html", "pension",
                    SITE.title("연금복권720+ 번호 생성기 · 등수별 당첨금"),
                    f"연금복권720+ 조와 6자리 번호를 무작위로 뽑아요. 1등은 매월 {won(first['monthly'])}씩 "
                    f"{first['months'] // 12}년 동안 받고, 세금을 떼면 매월 {won(ranks[0]['net'])}이에요. 등수별 당첨금과 구매 방법도 정리했어요.",
                    ["common.js", "pension.js"], {"pension_ranks": ranks}, "WebApplication", self.latest_date)


# ───────── Font ─────────
class FontSubset:
    def __init__(self, url: str, cache: Path):
        self.url, self.cache = url, cache

    def path(self) -> Path:
        if not self.cache.exists():
            download(self.url, self.cache)
        return self.cache

    def build(self, text: str) -> bytes:
        from fontTools import subset  # requires: pip install -r requirements.txt

        options = subset.Options()
        options.flavor = "woff2"
        options.layout_features = ["*"]
        font = subset.load_font(str(self.path()), options)
        subsetter = subset.Subsetter(options)
        subsetter.populate(text="".join(set(text) | set(string.printable)))
        subsetter.subset(font)
        buffer = io.BytesIO()
        subset.save_font(font, buffer, options)
        return buffer.getvalue()

    @staticmethod
    def face(src: str) -> str:
        return (f'@font-face {{ font-family: "{FONT_FAMILY}"; font-weight: {FONT_WEIGHT_RANGE}; '
                f'font-display: swap; src: url({src}) format("woff2"); }}\n')


# ───────── Images ─────────
class SiteImages:
    """og.png preview and favicon, drawn in the same ball style as the pages."""

    def __init__(self, summary: Summary, font_path: Path):
        self.summary, self.font_path = summary, font_path

    def font(self, size: int, weight: int):
        from PIL import ImageFont

        font = ImageFont.truetype(str(self.font_path), size)
        font.set_variation_by_axes([weight])
        return font

    @staticmethod
    def ball(draw, x: float, y: float, size: float, n: int, font) -> None:
        draw.ellipse((x, y, x + size, y + size), fill=TOKENS.color(f"ball-{TOKENS.ball_band(n)}"))
        draw.text((x + size / 2, y + size / 2), str(n), font=font, fill=TOKENS.color("ball-text"), anchor="mm")

    def favicon(self, out: Path) -> None:
        """A single PICK_COUNT ball (the 6 of 6/45), saved as a multi-size .ico."""
        from PIL import Image, ImageDraw

        size = max(SITE.favicon_sizes)
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        self.ball(ImageDraw.Draw(img), 0, 0, size - 1, PICK_COUNT, self.font(round(size * 0.62), 800))
        img.save(out, sizes=[(s, s) for s in SITE.favicon_sizes])

    def og(self, out: Path) -> None:
        from PIL import Image, ImageDraw

        width, height = SITE.og_size
        pad, ball, gap = 80, 104, 20
        img = Image.new("RGB", (width, height), TOKENS.color("bg"))
        draw = ImageDraw.Draw(img)
        ink, muted = TOKENS.color("ink"), TOKENS.color("muted")
        draw.text((pad, pad), "로또 6/45 데이터 실험실", font=self.font(34, 600), fill=muted)
        draw.text((pad, pad + 52), SITE.name, font=self.font(92, 800), fill=ink)
        draw.text((pad, pad + 172), f"최신 {self.summary.latest.no}회 · {self.summary.latest.date}",
                  font=self.font(34, 600), fill=muted)
        x, y = pad, height - pad - ball
        number_font, plus_font = self.font(46, 700), self.font(52, 600)
        for n in [*self.summary.latest.numbers, None, self.summary.latest.bonus]:
            if n is None:
                draw.text((x + 4, y + ball / 2), "+", font=plus_font, fill=muted, anchor="lm")
                x += 52
                continue
            self.ball(draw, x, y, ball, n, number_font)
            x += ball + gap
        img.save(out, optimize=True)


def llms_txt(pages: list[Page], summary: Summary) -> str:
    """Plain-text site map for AI assistants (llmstxt.org). Google ignores it; other assistants may read it."""
    sections = [p for p in pages if p.indexable and p.path in {n.path for n in NAV} | {ABOUT_PATH}]
    latest = summary.latest
    lines = [f"# {SITE.name}", "", f"> {summary.description}", "", "## 주요 페이지"]
    lines += [f"- [{p.title.split(' | ')[0]}]({p.url}): {p.description}" for p in sections]
    lines += ["", "## 핵심 정보",
              f"- 최신 회차: {latest.no}회 ({date_ko(latest.date)}), 당첨번호 {Summary.join(latest.numbers)}, 보너스 {latest.bonus}",
              f"- 회차별 페이지: {SITE.absolute(NAV_PATH['draws'])}{{회차}}/ 형식 (1~{latest.no}회)",
              f"- 데이터 출처: 동행복권 공개 당첨번호 ({SITE.official_url}), 매주 토요일 추첨 후 다음 날 오전 자동 업데이트",
              "- 번호 생성과 분석은 재미용이며 당첨 확률을 높이지 않아요",
              f"- 문의: {SITE.email}", ""]
    return "\n".join(lines)


RSS_ITEMS = 20


def rss(pages: list[Page]) -> str:
    """Latest draws and every analysis article; Naver Search Advisor accepts an RSS feed for faster crawling."""
    from email.utils import format_datetime
    from datetime import datetime, timezone
    from xml.sax.saxutils import escape

    draws = sorted((p for p in pages if p.template == "draw.html"), key=lambda p: p.lastmod, reverse=True)[:RSS_ITEMS]
    articles = [p for p in pages if p.template == "article.html"]
    def item(p: Page) -> str:
        when = format_datetime(datetime.fromisoformat(p.lastmod).replace(tzinfo=timezone.utc))
        return (f"<item><title>{escape(p.title.split(' | ')[0])}</title><link>{p.url}</link><guid>{p.url}</guid>"
                f"<description>{escape(p.description)}</description><pubDate>{when}</pubDate></item>")
    items = "\n".join(item(p) for p in [*draws, *articles])
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0"><channel>'
            f"<title>{escape(SITE.name)}</title><link>{SITE.url}</link>"
            f"<description>{escape('로또 6/45 회차별 당첨번호와 데이터 분석 글')}</description><language>{SITE.lang}</language>\n"
            f"{items}\n</channel></rss>\n")


def robots() -> str:
    """Allow everything and point crawlers at the sitemap (only honoured at a domain root)."""
    return f"User-agent: *\nAllow: /\n\nSitemap: {SITE.absolute(SITEMAP_INDEX)}\n"


SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"
SITEMAP_INDEX = "sitemap.xml"          # the URL already submitted to Search Console and named in robots.txt


def sitemap_group(page: Page) -> str:
    """Child sitemap a page belongs to; Search Console reports indexed counts per child."""
    return "draws" if page.template == "draw.html" else "pages"


def sitemap(pages: list[Page]) -> str:
    urls = "\n".join(f"  <url><loc>{p.url}</loc><lastmod>{p.lastmod}</lastmod></url>" for p in pages)
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="{SITEMAP_NS}">\n{urls}\n</urlset>\n'


def sitemaps(pages: list[Page]) -> dict[str, str]:
    """file name -> XML: one child sitemap per group, plus the index that lists them."""
    groups: dict[str, list[Page]] = {}
    for p in pages:
        if p.indexable:
            groups.setdefault(f"sitemap-{sitemap_group(p)}.xml", []).append(p)
    entries = "\n".join(f"  <sitemap><loc>{SITE.absolute(name)}</loc><lastmod>{max(p.lastmod for p in group)}</lastmod></sitemap>"
                        for name, group in groups.items())
    index = f'<?xml version="1.0" encoding="UTF-8"?>\n<sitemapindex xmlns="{SITEMAP_NS}">\n{entries}\n</sitemapindex>\n'
    return {name: sitemap(group) for name, group in groups.items()} | {SITEMAP_INDEX: index}


# ───────── Builder ─────────
class SiteBuilder:
    def __init__(self, draws: list[Draw]):
        self.draws = draws
        self.summary = Summary.of(draws)
        self.env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=True, undefined=StrictUndefined,
                               trim_blocks=True, lstrip_blocks=True)
        self.env.globals.update(site=SITE, nav=NAV, rules=RULES, summary=self.summary,
                                ball_band=TOKENS.ball_band, draw_path=draw_path, date_ko=date_ko, date_dot=date_dot, won_eok=won_eok, won_man=won_man, years_months=years_months,
                                about_path=ABOUT_PATH, privacy_path=PRIVACY_PATH, nav_path=NAV_PATH)
        self.env.filters["josa"] = josa
        self.fonts = FontSubset(FONT_URL, FONT_CACHE)
        self.version = self.source_hash()

    def source_hash(self) -> str:
        digest = hashlib.sha256(str(self.summary.latest.no).encode())
        for path in sorted([*SRC.rglob("*"), Path(__file__)]):
            if path.is_file():
                digest.update(path.read_bytes())
        return digest.hexdigest()[:10]

    @staticmethod
    def js(name: str) -> str:
        return (JS_DIR / name).read_text(encoding="utf-8")

    def render(self, page: Page, inline: bool = False, css_inline: str = "") -> str:
        assets = ({"css_inline": css_inline, "js": [self.js(s) for s in page.scripts]} if inline else
                  {"css": f"{ASSETS}site.css?v={self.version}", "js": [f"{ASSETS}{s}?v={self.version}" for s in page.scripts]})
        return self.env.get_template(page.template).render(page=page, root=page.root, inline=inline, assets=assets, **page.context)

    def build(self) -> list[Page]:
        if OUT.exists():
            shutil.rmtree(OUT)
        site_pages = SitePages(self.draws, self.summary)
        self.env.globals["link_for"] = lambda key: site_pages.links[key][1]
        pages = site_pages.all()
        rendered = [(page, self.render(page)) for page in pages]

        scripts = sorted({s for page in pages for s in page.scripts})
        glyph_text = "".join(html for _, html in rendered) + "".join(self.js(s) for s in scripts) + BASE_CSS.read_text(encoding="utf-8")
        font = self.fonts.build(glyph_text)
        css = BASE_CSS.read_text(encoding="utf-8")

        self.write(f"{ASSETS}{FONT_FILE}", font)
        self.write(f"{ASSETS}site.css", FontSubset.face(f"{FONT_FILE}?v={self.version}") + css)
        for script in scripts:
            self.write(f"{ASSETS}{script}", self.js(script))
        for page, html in rendered:
            self.write(f"{page.path}{page.output}", html)
        for name, xml in sitemaps(pages).items():
            self.write(name, xml)
        self.write("robots.txt", robots())
        self.write("rss.xml", rss(pages))
        self.write("llms.txt", llms_txt(pages, self.summary))
        if SITE.adsense_client:
            self.write("ads.txt", ADS_TXT_GOOGLE.format(pub=SITE.adsense_client.removeprefix("ca-")) + "\n")
        self.write("CNAME", f"{SITE.domain}\n")
        images = SiteImages(self.summary, self.fonts.path())
        images.og(OUT / SITE.og_image)
        images.favicon(OUT / SITE.favicon)

        inline_css = FontSubset.face(f"data:font/woff2;base64,{base64.b64encode(font).decode()}") + css
        CACHE.mkdir(exist_ok=True)
        ARTIFACT_FILE.write_text(self.render(pages[0], inline=True, css_inline=inline_css), encoding="utf-8")
        return pages

    @staticmethod
    def write(relative: str, content: str | bytes) -> None:
        target = OUT / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--update", action="store_true", help="download the latest draw history first")
    args = parser.parse_args()

    repo = DrawRepository(DATA_FILE, DATA_URL)
    if args.update:
        repo.update()
    draws = repo.load()
    pages = SiteBuilder(draws).build()
    print(f"Built {len(pages)} pages into {OUT.name}/: draws 1-{draws[-1].no}")


if __name__ == "__main__":
    main()
