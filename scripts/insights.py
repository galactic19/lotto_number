"""Data-driven articles for /guide/ and the per-draw summary paragraph.

Every number in the copy is computed from the draw history at build time, so the articles stay current
and say things no other site can copy word for word. Copy follows plain 해요체.
"""
from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Callable

TOP_N = 10                 # rows in ranking tables
CLUSTER_SPAN = 15          # six numbers within this span read as "몰린 조합"
LOTTO_PRICE_CUT = "2004년 8월"  # one game went from 2,000원 to 1,000원


@dataclass(frozen=True)
class Table:
    headers: list[str]
    rows: list[list[str]]
    numeric: tuple[int, ...] = ()        # column indexes aligned right


@dataclass(frozen=True)
class Section:
    heading: str
    paragraphs: list[str]
    table: Table | None = None


@dataclass(frozen=True)
class Article:
    slug: str
    title: str
    description: str
    lede: list[str]
    findings: list[str]
    sections: list[Section]
    method: str
    related: list[str] = field(default_factory=list)   # NAV keys or article slugs
    sources: list[tuple[str, str]] = field(default_factory=list)   # (label, url) for facts not computed here


# Final consonant of the last spoken unit of a number: 영 일 이 삼 사 오 육 칠 팔 구 / 십 백 천 만
_DIGIT_FINAL = {"0": True, "1": True, "2": False, "3": True, "4": False, "5": False,
                "6": True, "7": True, "8": True, "9": False}


def num_josa(n: int, pair: str) -> str:
    """Particle for a number as Koreans read it: num_josa(91, "은/는") -> "91은"."""
    with_final, without_final = pair.split("/")
    text = str(n)
    stripped = text.rstrip("0")
    if stripped != text:                     # 10 십, 100 백, 1000 천, 10000 만 all end in a consonant
        has_final = True
    else:
        has_final = _DIGIT_FINAL[text[-1]]
    if pair == "으로/로" and text[-1] in "178" and stripped == text:   # ㄹ final takes 로
        return f"{text}{without_final}"
    return f"{text}{with_final if has_final else without_final}"


def won(n: float) -> str:
    return f"{round(n):,}원"


def eok(n: float) -> str:
    """Amounts in 억 원, one decimal under 100억."""
    v = n / 10 ** 8
    return f"{v:,.1f}억 원" if v < 100 else f"{v:,.0f}억 원"


def pct(part: float, whole: float, digits: int = 1) -> str:
    return f"{part / whole * 100:.{digits}f}%"


class Insights:
    """Facts about the history, computed once and shared by articles and draw pages."""

    def __init__(self, draws, draw_path: Callable, date_ko: Callable, tax: Callable, rules: dict):
        self.draws, self.draw_path, self.date_ko, self.tax, self.rules = draws, draw_path, date_ko, tax, rules
        self.by_no = {d.no: d for d in draws}
        self.latest = draws[-1]
        self.prize_rank = {d.no: i + 1 for i, d in enumerate(sorted(draws, key=lambda d: -d.first.prize))}
        winners = [d.first.winners for d in draws if d.first.winners]
        self.winners_mean = statistics.mean(winners)
        sums = sorted(sum(d.numbers) for d in draws)
        self.sum_rank = {s: sum(x < s for x in sums) / len(sums) for s in set(sums)}
        self.gaps, self.longest_gap = self._gaps()

    def _gaps(self):
        """Per draw: how long each number had been away. Overall: each number's record absence."""
        last, per_draw, record = {}, {}, {}
        for d in self.draws:
            per_draw[d.no] = {n: d.no - last[n] for n in d.numbers if n in last}
            for n in d.numbers:
                if n in last and d.no - last[n] > record.get(n, (0,))[0]:
                    record[n] = (d.no - last[n], last[n], d.no)
                last[n] = d.no
        current = {n: self.latest.no - last[n] for n in last}
        self.current_gap = current
        return per_draw, record

    def cell(self, d) -> tuple[str, str]:
        """A table cell that links a draw number to its page: (text, path)."""
        return (f"{d.no}회", self.draw_path(d))

    # ───────── per-draw paragraph ─────────
    def draw_summary(self, d) -> list[tuple[str, str | None]]:
        """Sentences unique to one draw, each with the article or page key that explains it further."""
        total = len(self.draws)
        out = []
        if d.first.winners:
            rank = self.prize_rank[d.no]
            share = rank / total
            where = (f"상위 {share * 100:.0f}%에 드는 큰 금액이에요" if share <= 0.3 else
                     f"하위 {(1 - share) * 100:.0f}%에 드는 작은 금액이에요" if share >= 0.7 else "중간쯤 되는 금액이에요")
            out.append((f"1등 1인당 당첨금 {won(d.first.prize)}은 1회부터 {total}회까지 {total}개 회차 중 {rank}번째로, {where}.",
                        "top-prizes"))
            more = d.first.winners > self.winners_mean
            out.append((f"1등은 {d.first.winners}명으로, 회차 평균({self.winners_mean:.1f}명)보다 {'많았어요' if more else '적었어요'}.",
                        "most-winners"))
        prev = self.by_no.get(d.no - 1)
        if prev and not prev.first.winners:
            out.append((f"직전 {prev.no}회에 1등이 없어서, 이월된 당첨금이 더해진 회차예요.", "carryovers"))
        if prev:
            again = sorted(set(d.numbers) & set(prev.numbers))
            out.append((f"지난 회차 번호 중 {', '.join(map(str, again))}번이 다시 나왔어요." if again
                        else "지난 회차 번호는 하나도 다시 나오지 않았어요.", "patterns"))
        gaps = self.gaps.get(d.no, {})
        if gaps:
            n, g = max(gaps.items(), key=lambda x: x[1])
            if g > 1:
                out.append((f"{n}번은 {g}회 만에 다시 나와서, 이번 번호 중 가장 오래 쉬었던 번호예요.", "longest-gaps"))
        total_sum = sum(d.numbers)
        share = self.sum_rank[total_sum]
        side = "작은" if share < 0.4 else "큰" if share > 0.6 else "보통인"
        out.append((f"당첨번호 6개를 더하면 {num_josa(total_sum, '으로/로')}, 역대 회차 가운데 {side} 편이에요"
                    f"(합계가 이보다 작았던 회차 {share * 100:.0f}%).", None))
        return out

    # ───────── articles ─────────
    def articles(self) -> list[Article]:
        return [self.claim_guide(), self.tax_guide(), self.lotto_vs_pension(), self.auto_manual(), self.top_prizes(),
                self.most_winners(), self.carryovers(), self.longest_gaps(), self.sales_trend()]

    # ───────── practical guides (facts from rules.json, examples from the data) ─────────
    def _official(self) -> list[tuple[str, str]]:
        return [("동행복권 당첨자 가이드", self.rules["claim"]["source"])]

    def _median_first(self, last_n: int = 100) -> int:
        return round(statistics.median(d.first.prize for d in self.draws[-last_n:] if d.first.winners))

    def claim_guide(self) -> Article:
        c, latest = self.rules["claim"], self.latest
        net = self.tax(latest.first.prize).net
        places = Table(["등수", "판매점에서 산 경우", "인터넷으로 산 경우", "준비물"],
                       [[x["rank"], x["store"], x["online"], x["bring"]] for x in c["places"]])
        gifts = Table(["받는 사람", "10년간 세금 없이 줄 수 있는 금액"],
                      [[g["label"], won(g["deduction"])] for g in self.rules["gift"]["relations"] if g["deduction"]], (1,))
        return Article(
            "how-to-claim", "로또 1등 당첨되면 해야 할 일: 수령 장소, 준비물, 기한",
            f"로또 1등은 NH농협은행 본점에서 신분증과 당첨복권을 내고 받아요. 기한은 {c['deadline']}이에요. "
            "등수별 수령 장소와 세금, 가족에게 나눠 줄 때 알아 둘 점을 정리했어요.",
            ["로또 1등에 당첨되면 무엇부터 해야 할까요?",
             "동행복권 공식 당첨자 가이드를 바탕으로, 등수별 수령 장소와 준비물, 기한을 정리했어요."],
            [f"1등은 NH농협은행 본점에서 받아요. 준비물은 당첨복권과 신분증이에요.",
             f"수령 기한은 {c['deadline']}이에요. 지나면 당첨금은 복권기금으로 넘어가요.",
             f"당첨금은 세금을 뗀 뒤 농협은행 계좌로 들어와요. {latest.no}회 1등이라면 {won(net)}이에요."],
            [Section("등수별 수령 장소", [
                "1등과 2등은 농협은행에서, 4등과 5등은 로또 판매점에서 받아요.",
                f"공식 안내에 나오지 않는 부분은 그렇다고 표시했어요. 이런 부분은 동행복권 고객센터({c['phone']})에서 확인하세요."],
                places),
             Section("1등 당첨금 받는 순서", [
                 "① 번호를 확인하면 복권 뒷면에 바로 서명하세요. 공식 안내에서도 꼭 서명하라고 해요.",
                 "② 복권을 접거나 젖지 않게 보관하세요. 훼손된 복권은 절반 이상 원래 모양이 남아 있고 컴퓨터가 읽을 수 있을 때만 당첨금을 줘요.",
                 "③ 신분증과 당첨복권을 챙겨 NH농협은행 본점에 가세요. 본인 확인을 마치면 당일에 받을 수 있어요.",
                 "④ 당첨금은 현금이 아니라 농협은행 계좌로 들어오고, 받은 직후부터 전국 농협은행에서 찾을 수 있어요."]),
             Section("기한을 넘기면 어떻게 되나요?", [
                 f"당첨금은 {c['deadline']} 안에 받아야 해요. 마지막 날이 은행 휴일이면 다음 영업일까지 받을 수 있어요.",
                 "기한이 지나면 당첨금은 복권기금으로 넘어가서, 다시 찾을 수 없어요."]),
             Section("가족에게 나눠 주면 세금이 붙나요?", [
                 "당첨금을 가족에게 주면 증여세가 붙을 수 있어요. 아래 금액까지는 10년 동안 합쳐서 세금 없이 줄 수 있어요.",
                 "누구에게 얼마를 주면 세금이 얼마인지는 증여세 계산기에서 바로 계산해 볼 수 있어요. "
                 "금액이 크다면 세무 전문가와 먼저 상의하는 게 안전해요."], gifts)],
            "수령 장소, 준비물, 기한, 증여 공제 금액은 동행복권 당첨자 가이드에 나온 내용을 옮겼어요. "
            "실수령액 예시는 최신 회차 1등 당첨금에 세금을 계산해 넣었어요. 제도는 바뀔 수 있으니, 당첨되면 꼭 공식 안내를 다시 확인하세요.",
            ["gift", "tax-guide", "calculator"], self._official())

    def tax_guide(self) -> Article:
        t = self.rules["tax"]
        examples = []
        for label, rank in (("5등", 4), ("4등", 3), ("3등", 2), ("2등", 1)):
            vals = [d.divisions[rank].prize for d in self.draws[-100:] if len(d.divisions) > rank and d.divisions[rank].winners]
            if vals:
                examples.append((f"{label} (최근 100회 평균)", round(statistics.mean(vals))))
        median = self._median_first()
        examples.append(("1등 (최근 100회 중간값)", median))
        rows = [[name, won(v), won(self.tax(v).tax), won(self.tax(v).net)] for name, v in examples]
        wrong = round(median * t["brackets"][-1]["rate"])
        right = self.tax(median).tax
        brackets = ", ".join(f"{b['range']} {round(b['rate'] * 100)}%" for b in t["brackets"])
        return Article(
            "tax-guide", "로또 당첨금 세금 계산법 정리",
            f"로또 당첨금은 {won(t['taxFreeLimit'])}까지 세금이 없고, 그 위로는 {brackets}를 떼요. "
            "등수별 실제 세금과 자주 하는 계산 실수를 정리했어요.",
            ["로또 당첨금에서 세금은 얼마나 빠질까요?",
             "세율은 간단하지만 구간을 나눠 계산해야 해서 헷갈리기 쉬워요. 실제 당첨금으로 예를 들어 정리했어요."],
            [f"당첨금이 {won(t['taxFreeLimit'])} 이하면 세금이 없어요. 4등과 5등은 보통 그대로 다 받아요.",
             f"{t['brackets'][0]['range']} 부분은 {round(t['brackets'][0]['rate'] * 100)}%, 넘는 부분만 {round(t['brackets'][-1]['rate'] * 100)}%예요.",
             f"최근 1등(중간값 {won(median)})이라면 세금은 {won(right)}이에요. 전체에 33%를 곱하면 {won(wrong - right)}을 더 많이 계산하게 돼요."],
            [Section("등수별 세금 예시", ["최근 100회 실제 당첨금으로 계산했어요."],
                     Table(["등수", "당첨금", "세금", "받는 돈"], rows, (1, 2, 3))),
             Section("세금은 이렇게 계산해요", [
                 f"① 당첨금에서 복권 한 장 값({won(t['ticketPrice'])})을 먼저 빼요.",
                 f"② 그 금액 중 {t['brackets'][0]['range']} 부분에 {round(t['brackets'][0]['rate'] * 100)}%를 곱해요. {t['brackets'][0]['detail']}예요.",
                 f"③ 3억 원을 넘는 부분에는 {round(t['brackets'][-1]['rate'] * 100)}%를 곱해요. {t['brackets'][-1]['detail']}예요.",
                 "④ 두 금액을 더한 게 세금이에요. 당첨금은 세금을 뗀 금액으로 지급돼요."]),
             Section("자주 하는 실수", [
                 f"가장 흔한 실수는 1등 당첨금 전체에 33%를 곱하는 거예요. {won(median)}이라면 {won(wrong)}으로 계산되지만, "
                 f"실제 세금은 {won(right)}이에요.",
                 f"예전 정보도 조심하세요. 2022년까지는 {won(self.rules['claim']['taxFreeLimitBefore2023'])}만 넘어도 세금을 냈지만, "
                 f"2023년부터는 {won(t['taxFreeLimit'])}까지 세금이 없어요."])],
            "세율은 동행복권 당첨자 가이드의 원천징수 기준을 따랐고, 예시 금액은 최근 100회의 실제 당첨금으로 계산했어요.",
            ["how-to-claim", "calculator", "top-prizes"], self._official())

    def lotto_vs_pension(self) -> Article:
        pen, t = self.rules["pension"], self.rules["tax"]
        first_p = pen["ranks"][0]
        pension_total = first_p["monthly"] * first_p["months"]
        pension_net = self.tax(first_p["monthly"], deduct_ticket=False).net * first_p["months"]
        pension_odds = pen["groups"] * 10 ** pen["digits"]
        from math import comb
        lotto_odds = comb(45, 6)
        median = self._median_first()
        lotto_net = self.tax(median).net
        ev_lotto = median / lotto_odds
        ev_pension = pension_total / pension_odds
        rows = [["한 장 값", won(t["ticketPrice"]), won(pen["ticketPrice"])],
                ["1등 확률", f"1/{lotto_odds:,}", f"1/{pension_odds:,}"],
                ["1등 당첨금 (세전)", f"{won(median)} (최근 중간값)", f"매월 {won(first_p['monthly'])} × {first_p['months'] // 12}년 = {won(pension_total)}"],
                ["1등 받는 돈 (세후)", won(lotto_net), f"매월 {won(self.tax(first_p['monthly'], deduct_ticket=False).net)}, 모두 {won(pension_net)}"],
                ["받는 방식", "한 번에 받음", f"{first_p['months'] // 12}년 동안 매월 나눠 받음"],
                ["한 장당 1등 기대 금액", won(ev_lotto), won(ev_pension)]]
        return Article(
            "lotto-vs-pension", "로또 vs 연금복권720+, 뭐가 더 이득일까",
            f"로또 1등 확률은 1/{lotto_odds:,}, 연금복권 1등은 1/{pension_odds:,}이에요. "
            "확률, 당첨금, 세금, 받는 방식을 같은 기준으로 비교했어요.",
            ["로또와 연금복권, 같은 천 원이면 어디에 쓰는 게 나을까요?",
             "두 복권의 1등을 확률, 금액, 세금, 받는 방식으로 나란히 비교했어요."],
            [f"1등 확률은 연금복권이 약 {lotto_odds / pension_odds:.1f}배 높아요.",
             f"1등 당첨금은 로또가 크지만, 세금을 떼면 로또 {won(lotto_net)}, 연금복권 {won(pension_net)}으로 차이가 줄어요.",
             f"한 장당 1등 기대 금액은 로또 {won(ev_lotto)}, 연금복권 {won(ev_pension)}이에요. 둘 다 한 장 값보다 훨씬 작아요."],
            [Section("한눈에 비교", ["로또 1등 금액은 최근 100회 중간값을 썼어요. 회차마다 달라요."],
                     Table(["", "로또 6/45", "연금복권720+"], rows)),
             Section("어떤 사람에게 맞을까요?", [
                 "큰돈을 한 번에 받고 싶다면 로또예요. 다만 1등이 여러 명이면 나눠 가져서 금액이 줄어요.",
                 f"매달 꾸준한 돈을 원하면 연금복권이에요. 1등은 {first_p['months'] // 12}년 동안 매월 같은 금액을 받아요. "
                 "대신 물가가 오르면 나중에 받는 돈의 가치는 조금씩 줄어요.",
                 "어느 쪽이든 한 장당 기대 금액은 한 장 값보다 작아요. 재미로 즐길 만큼만 사는 게 좋아요."])],
            "확률은 각 복권의 전체 조합 수로 계산했어요(로또 45개 중 6개, 연금복권 5개 조 × 6자리). "
            "기대 금액은 1등 당첨금을 1등 확률로 나눈 값이고, 2등 이하는 넣지 않았어요. 연금복권 세금은 매월 22%로 계산했어요.",
            ["pension", "calculator", "tax-guide"], self._official())


    def auto_manual(self) -> Article:
        rows = [(d, d.combo) for d in self.draws if d.combo]
        start = rows[0][0]
        totals = Counter()
        yearly = defaultdict(Counter)
        for d, combo in rows:
            totals.update(combo)
            yearly[d.date[:4]].update(combo)
        auto, manual, semi = (totals.get(k, 0) for k in ("auto", "manual", "semi_auto"))
        everyone = auto + manual + semi
        first_year = start.date[:4]
        table_rows = [[y + (f" ({start.no}회부터)" if y == first_year else ""), f"{c.get('auto', 0):,}명",
                       f"{c.get('manual', 0):,}명", f"{c.get('semi_auto', 0):,}명", pct(c.get('auto', 0), sum(c.values()))]
                      for y, c in sorted(yearly.items(), reverse=True)]
        spikes = sorted(rows, key=lambda r: -r[1].get("manual", 0))[:5]
        clustered = [d for d, _ in spikes if d.numbers[-1] - d.numbers[0] <= CLUSTER_SPAN]
        semi_from = next(d for d, c in rows if c.get("semi_auto"))
        recent = sorted(yearly)[-3:]
        recent_share = sum(yearly[y].get("auto", 0) for y in recent) / sum(sum(yearly[y].values()) for y in recent)
        return Article(
            "auto-vs-manual", "로또 1등, 자동이 많을까 수동이 많을까",
            f"{start.no}회부터 {self.latest.no}회까지 1등 {everyone:,}명을 자동, 수동, 반자동으로 나눠 봤어요. "
            f"자동이 {pct(auto, everyone, 0)}로 가장 많았어요.",
            [f"번호를 직접 고르는 게 나을까, 기계에 맡기는 게 나을까요?",
             f"동행복권이 구매 방식을 공개하기 시작한 {start.no}회({self.date_ko(start.date)})부터 {self.latest.no}회까지, "
             f"1등 {everyone:,}명의 구매 방식을 모두 세어 봤어요."],
            [f"자동 {auto:,}명({pct(auto, everyone)}), 수동 {manual:,}명({pct(manual, everyone)}), 반자동 {semi:,}명({pct(semi, everyone)})이에요.",
             f"최근 3년({recent[0]}~{recent[-1]}년)만 보면 자동 비율은 {recent_share * 100:.1f}%예요.",
             "자동이 많은 건 자동이 더 잘 맞아서가 아니라, 자동으로 사는 사람이 더 많아서일 가능성이 커요."],
            [Section("연도별 1등 구매 방식", ["해마다 1등이 어떤 방식으로 산 표에서 나왔는지 정리했어요.",
                                            f"반자동은 번호 일부만 직접 고르고 나머지는 기계에 맡기는 방식이에요. "
                                            f"{semi_from.no}회({self.date_ko(semi_from.date)})부터 따로 집계되기 시작했어요."],
                     Table(["연도", "자동", "수동", "반자동", "자동 비율"], table_rows, (1, 2, 3, 4))),
             Section("수동 1등이 유난히 많았던 회차", [
                 "수동 1등이 한꺼번에 많이 나온 회차는 대부분 1등 전체 인원도 많았어요.",
                 "같은 번호를 여러 장 산 사람이 있거나, 많은 사람이 즐겨 고르는 모양의 번호가 당첨됐을 때 이런 일이 생겨요."
                 + (f" {', '.join(f'{d.no}회' for d in clustered)}처럼 번호 6개가 {CLUSTER_SPAN}칸 안에 몰린 조합도 보여요."
                    if clustered else "")],
                     Table(["회차", "추첨일", "수동", "1등 전체", "당첨번호"],
                           [[self.cell(d), self.date_ko(d.date), f"{c.get('manual', 0)}명", f"{d.first.winners}명",
                             " ".join(map(str, d.numbers))] for d, c in spikes], (2, 3))),
             Section("그럼 자동으로 사는 게 유리할까요?", [
                 "아니에요. 자동이든 수동이든 한 게임이 1등이 될 확률은 똑같이 1/8,145,060이에요.",
                 "1등 중 자동이 많은 건 판매된 표 중에 자동이 많기 때문으로 보는 게 자연스러워요. "
                 "다만 동행복권은 자동과 수동의 판매 비율을 따로 공개하지 않아서, 정확히 비교할 수는 없어요.",
                 "한 가지 차이는 있어요. 수동으로 생일이나 연속번호처럼 많은 사람이 고르는 번호를 고르면, "
                 "당첨됐을 때 1등을 여러 명이 나눠 가져서 1인당 금액이 줄어들 수 있어요."])],
            "1등 당첨자의 구매 방식은 회차별로 공개된 자동·수동·반자동 인원을 그대로 더했어요. "
            f"구매 방식이 공개되지 않은 {start.no - 1}회 이전은 빠져 있어요.",
            ["most-winners", "check"])

    def _prize_table(self, draws, extra: Callable = None, extra_head: str = "") -> Table:
        rows = []
        for i, d in enumerate(draws, 1):
            row = [f"{i}", self.cell(d), self.date_ko(d.date), f"{d.first.winners}명", won(d.first.prize)]
            if extra:
                row.append(extra(d))
            rows.append(row)
        return Table(["순위", "회차", "추첨일", "1등", "1인당 당첨금"] + ([extra_head] if extra else []), rows, (3, 4))

    def top_prizes(self) -> Article:
        top = sorted(self.draws, key=lambda d: -d.first.prize)[:TOP_N]
        early = sum(d.date[:4] <= "2004" for d in top)
        carried = [d for d in top if (p := self.by_no.get(d.no - 1)) and not p.first.winners]
        modern = [d for d in top if d.date[:4] > "2004"]
        best = top[0]
        decade_start = str(int(self.latest.date[:4]) - 9)
        recent = sorted((d for d in self.draws if d.date[:4] >= decade_start), key=lambda d: -d.first.prize)[:5]
        return Article(
            "top-prizes", f"역대 로또 1등 당첨금 순위 TOP {TOP_N}",
            f"1회부터 {self.latest.no}회까지 1등 1인당 당첨금이 가장 컸던 {TOP_N}개 회차예요. "
            f"1위는 {best.no}회의 {eok(best.first.prize)}이에요.",
            [f"로또 1등 당첨금은 회차마다 수십 배씩 차이가 나요.",
             f"1회부터 {self.latest.no}회까지 1등 1인당 당첨금이 가장 컸던 회차를 순서대로 모았어요."],
            [f"1위는 {best.no}회({self.date_ko(best.date)})의 {won(best.first.prize)}이에요.",
             f"상위 {TOP_N}개 중 {early}개가 로또 초창기인 2003~2004년 회차예요.",
             f"상위 {TOP_N}개 중 {len(carried)}개는 직전 회차에 1등이 없어서 당첨금이 이월된 회차였어요."],
            [Section(f"1등 당첨금 TOP {TOP_N}", ["1인당 받은 금액 기준이에요. 세금을 떼기 전 금액이에요."],
                     self._prize_table(top, lambda d: won(self.tax(d.first.prize).net) + (" · 직전 이월" if d in carried else ""),
                                       "세후 · 비고")),
             Section(f"최근 10년({decade_start}년 이후) TOP 5", [
                 "초창기 기록을 빼고 요즘 기준으로 보면 1등 당첨금은 훨씬 작아요.",
                 f"{decade_start}년 이후 가장 컸던 1등은 {recent[0].no}회의 {won(recent[0].first.prize)}이에요. "
                 f"세금을 떼면 {won(self.tax(recent[0].first.prize).net)}을 받았어요."],
                     self._prize_table(recent)),
             Section("왜 초창기에 몰려 있을까요?", [
                 f"초창기에는 한 게임 값이 2,000원이었고, 1등 당첨자가 없으면 당첨금이 다음 회차로 계속 쌓였어요. "
                 f"{LOTTO_PRICE_CUT}부터 한 게임 값이 1,000원으로 내려가면서, 한 회차에 쌓이는 금액도 작아졌어요.",
                 f"그 뒤로는 판매량이 늘어 1등이 거의 매주 여러 명 나와서, 한 사람이 큰 금액을 독차지하기 어려워졌어요."
                 + (f" 2005년 이후 회차로 {TOP_N}위 안에 든 건 {', '.join(f'{d.no}회' for d in modern)}뿐이에요." if modern else "")])],
            "1등 1인당 당첨금(세전)을 큰 순서로 정렬했어요. 이월 여부는 직전 회차 1등 당첨자가 0명인지로 판단했어요.",
            ["carryovers", "calculator"])

    def most_winners(self) -> Article:
        top = sorted(self.draws, key=lambda d: -d.first.winners)[:TOP_N]
        best = top[0]
        median_prize = statistics.median(d.first.prize for d in self.draws if d.first.winners)
        bands = [(0, 0, "0명 (이월)"), (1, 5, "1~5명"), (6, 10, "6~10명"), (11, 20, "11~20명"), (21, 10 ** 6, "21명 이상")]
        band_rows = []
        for lo, hi, label in bands:
            hit = [d for d in self.draws if lo <= d.first.winners <= hi]
            avg = statistics.mean(d.first.prize for d in hit) if hit and hi else 0
            band_rows.append([label, f"{len(hit)}회", pct(len(hit), len(self.draws)), won(avg) if avg else "-"])
        return Article(
            "most-winners", "1등이 가장 많이 나온 로또 회차",
            f"한 회차에 1등이 가장 많이 나온 건 {best.no}회의 {best.first.winners}명이에요. "
            "1등이 많을수록 1인당 당첨금이 얼마나 줄어드는지 정리했어요.",
            ["1등 당첨금은 그 회차 1등끼리 똑같이 나눠 가져요.",
             "그래서 1등이 많이 나온 회차는 1등이어도 받는 돈이 크게 줄어요. 1등이 가장 많이 나온 회차를 모았어요."],
            [f"최다 기록은 {best.no}회({self.date_ko(best.date)})로, 1등이 {best.first.winners}명이었어요.",
             f"이때 1인당 당첨금은 {won(best.first.prize)}으로, 전체 회차의 1인당 당첨금 중간값({won(median_prize)})보다 훨씬 적어요.",
             f"1등은 회차마다 평균 {self.winners_mean:.1f}명 나와요."],
            [Section(f"1등 당첨자 수 TOP {TOP_N}", ["당첨번호를 함께 적었어요. 어떤 번호 조합이 많이 겹쳤는지 볼 수 있어요."],
                     self._prize_table(top, lambda d: " ".join(map(str, d.numbers)), "당첨번호")),
             Section("1등은 보통 몇 명 나올까요?", [
                 "1등 인원별로 회차 수를 세고, 그때 1인당 당첨금 평균을 함께 적었어요.",
                 "1등이 많이 나올수록 1인당 금액이 확 줄어드는 게 보여요."],
                     Table(["1등 인원", "회차 수", "비율", "1인당 평균 당첨금"], band_rows, (1, 2, 3))),
             Section("1등을 덜 나눠 갖는 방법이 있을까요?", [
                 "당첨 확률을 올리는 방법은 없지만, 당첨됐을 때 나눠 가질 사람을 줄이는 방법은 있어요.",
                 "생일(1~31), 한 줄로 이어진 번호, 이전 회차 당첨번호처럼 많은 사람이 고르는 조합을 피하는 거예요. "
                 "같은 조합을 고른 사람이 적을수록, 1등이 됐을 때 혼자 받을 가능성이 커져요.",
                 "자동으로 사면 번호가 고르게 섞여서, 사람들이 몰리는 조합을 피하는 효과가 있어요."])],
            "1등 당첨자 수가 많은 순서로 정렬했어요. 같은 인원이면 최근 회차를 먼저 적었어요.",
            ["auto-vs-manual", "home"])

    def carryovers(self) -> Article:
        empty = [d for d in self.draws if not d.first.winners]
        last = empty[-1]
        since = self.latest.no - last.no
        rows = []
        for d in empty:
            nxt = self.by_no.get(d.no + 1)
            rows.append([self.cell(d), self.date_ko(d.date), " ".join(map(str, d.numbers)),
                         f"{nxt.no}회 {won(nxt.first.prize)}" if nxt and nxt.first.winners else "-"])
        early = sum(d.no <= 100 for d in empty)
        bumped = [self.by_no[d.no + 1].first.prize for d in empty if d.no + 1 in self.by_no and self.by_no[d.no + 1].first.winners]
        typical = statistics.median(d.first.prize for d in self.draws[:150] if d.first.winners)
        return Article(
            "carryovers", "1등이 안 나온 로또 회차 총정리 (이월)",
            f"1회부터 {self.latest.no}회까지 1등이 한 명도 없어서 당첨금이 이월된 회차는 {len(empty)}번이에요. "
            f"마지막 이월은 {last.no}회예요.",
            ["로또 1등이 한 명도 안 나오면, 1등 당첨금은 다음 회차 1등에게 넘어가요. 이걸 이월이라고 해요.",
             f"지금까지 이월이 있었던 회차를 모두 모았어요."],
            [f"이월은 모두 {len(empty)}번 있었고, 그중 {early}번이 100회 이전 초창기예요.",
             f"마지막 이월은 {last.no}회({self.date_ko(last.date)})예요. 그 뒤로 {since}회 동안 매주 1등이 나왔어요.",
             "판매량이 많아지면서, 1등이 한 명도 안 나올 가능성이 아주 낮아졌어요."],
            [Section("이월된 회차 전체", ["다음 회차 1등 1인당 당첨금을 함께 적었어요. 이월금이 더해진 금액이에요."],
                     Table(["회차", "추첨일", "당첨번호", "다음 회차 1등 1인당"], rows, (3,))),
             Section("이월되면 다음 회차 당첨금은 얼마나 커질까요?", [
                 f"이월 바로 다음 회차의 1등 1인당 당첨금은 평균 {eok(statistics.mean(bumped))}이었어요.",
                 f"같은 시기(1~150회) 1등 1인당 당첨금 중간값({eok(typical)})과 비교하면, "
                 f"약 {statistics.mean(bumped) / typical:.1f}배예요. 이월금이 다음 회차 1등에게 그대로 더해지기 때문이에요."]),
             Section("요즘은 왜 이월이 없을까요?", [
                 "한 회차에 팔리는 게임 수가 많아질수록, 그중 하나라도 1등 번호와 맞을 확률이 커져요.",
                 "요즘은 한 회차에 1억 게임 넘게 팔리는 경우가 많아요. 모든 조합(8,145,060개)보다 훨씬 많아서, "
                 "1등이 한 명도 안 나오는 일은 거의 일어나지 않아요."])],
            "1등 당첨자가 0명인 회차를 모두 찾았어요.",
            ["top-prizes", "draws"])

    def longest_gaps(self) -> Article:
        record = sorted(self.longest_gap.items(), key=lambda x: -x[1][0])[:TOP_N]
        current = sorted(self.current_gap.items(), key=lambda x: -x[1])[:TOP_N]
        n0, (g0, a0, b0) = record[0]
        chance = 6 / 45
        all_gaps = [g for gaps in self.gaps.values() for g in gaps.values()]
        gap_rows = []
        for limit in (10, 20, 30, 40, 50):
            seen = sum(g >= limit for g in all_gaps) / len(all_gaps)
            expected = (1 - chance) ** (limit - 1)
            gap_rows.append([f"{limit}회 이상", f"{seen * 100:.1f}%", f"{expected * 100:.1f}%"])
        return Article(
            "longest-gaps", "가장 오래 안 나온 로또 번호 기록",
            f"한 번호가 가장 오래 안 나온 기록은 {n0}번의 {g0}회예요. 지금 가장 오래 쉬고 있는 번호도 함께 정리했어요.",
            ["오래 안 나온 번호는 '이제 나올 때가 됐다'는 말을 자주 들어요.",
             "실제로 어떤 번호가 얼마나 오래 쉬었는지, 기록을 모두 찾아봤어요."],
            [f"역대 최장 기록은 {n0}번이에요. {a0}회에 나온 뒤 {b0}회에 다시 나오기까지 {g0}회 동안 안 나왔어요.",
             f"{self.latest.no}회 기준으로 가장 오래 쉬고 있는 번호는 {current[0][0]}번({current[0][1]}회째)이에요.",
             f"한 번호가 한 회차에 나올 확률은 매번 {chance * 100:.1f}%로 같아서, 오래 쉬었다고 더 잘 나오지는 않아요."],
            [Section("번호별 최장 미출현 기록", ["한 번 나온 뒤 다시 나올 때까지 가장 오래 걸린 기록이에요."],
                     Table(["번호", "기록", "구간"], [[f"{n}번", f"{g}회", f"{a}회 → {b}회"] for n, (g, a, b) in record], (1,))),
             Section(f"{self.latest.no}회 기준, 지금 쉬고 있는 번호", ["마지막으로 나온 뒤 지금까지 몇 회째 안 나왔는지예요."],
                     Table(["번호", "쉬고 있는 기간"], [[f"{n}번", f"{g}회째"] for n, g in current], (1,))),
             Section("긴 공백은 얼마나 자주 생길까요?", [
                 "번호가 다시 나오기까지 걸린 기간을 모두 모아, 긴 공백이 생긴 비율을 셌어요.",
                 "오른쪽은 매 회차 확률이 똑같다고 가정하고 계산한 값이에요. 실제 기록과 거의 같아요. "
                 "긴 공백은 특별한 신호가 아니라, 확률대로 생기는 일이라는 뜻이에요."],
                     Table(["다시 나오기까지", "실제 비율", "확률로 계산한 비율"], gap_rows, (1, 2))),
             Section("'나올 때가 된 번호'는 정말 있을까요?", [
                 f"없어요. 추첨 기계는 지난 결과를 기억하지 못해서, 어떤 번호든 매 회차 {chance * 100:.1f}% 확률로 나와요.",
                 f"그래서 한 번호가 다시 나오기까지는 평균 {1 / chance:.1f}회쯤 걸리지만, "
                 f"운에 따라 {g0}회처럼 아주 길어지기도 해요. 긴 공백은 이상한 일이 아니라 흔히 생기는 우연이에요."])],
            "각 번호가 나온 회차 사이의 간격을 모두 재서 가장 긴 것을 골랐어요.",
            ["patterns", "home"])

    def sales_trend(self) -> Article:
        yearly, counts = defaultdict(int), Counter()
        for d in self.draws:
            yearly[d.date[:4]] += d.sales
            counts[d.date[:4]] += 1
        years = sorted(y for y in yearly if counts[y] >= 50)            # full years only
        peak = max(years, key=lambda y: yearly[y])
        low = min((y for y in years if y > "2003"), key=lambda y: yearly[y])
        winners = defaultdict(int)
        for d in self.draws:
            winners[d.date[:4]] += d.first.winners
        rows = [[y, f"{counts[y]}회", eok(yearly[y]), eok(yearly[y] / counts[y]), f"{winners[y] / counts[y]:.1f}명"]
                for y in reversed(sorted(yearly))]
        top_sales = sorted(self.draws, key=lambda d: -d.sales)[:5]
        streak, k = 0, top_sales[0].no - 1
        while k in self.by_no and not self.by_no[k].first.winners:
            streak, k = streak + 1, k - 1
        recent_top = [d for d in top_sales[1:] if d.date[:4] == self.latest.date[:4]]
        this_year = self.latest.date[:4]
        return Article(
            "sales-trend", "연도별 로또 판매액 변화",
            f"로또 판매액은 {low}년 {eok(yearly[low])}에서 {peak}년 {eok(yearly[peak])}까지 늘었어요. 연도별 판매액과 회차당 평균을 정리했어요.",
            ["로또는 해마다 얼마나 팔릴까요?",
             "회차마다 공개되는 판매액을 연도별로 더해 봤어요."],
            [f"한 해 판매액이 가장 많았던 해는 {peak}년으로, {eok(yearly[peak])}이 팔렸어요.",
             f"초창기를 빼면 가장 적었던 해는 {low}년({eok(yearly[low])})이에요.",
             f"{this_year}년은 아직 진행 중이라 {counts[this_year]}회까지의 합계예요."],
            [Section("연도별 판매액", ["회차당 평균은 그해 판매액을 회차 수로 나눈 값이에요."],
                     Table(["연도", "회차 수", "판매액", "회차당 평균", "회차당 1등"], rows, (1, 2, 3, 4))),
             Section("한 회차 판매액이 가장 많았던 회차", [
                 f"한 회차 판매액이 가장 많았던 건 {top_sales[0].no}회로, {eok(top_sales[0].sales)}어치가 팔렸어요.",
                 (f"{top_sales[0].no}회 바로 전에는 {streak}회 연속으로 1등이 안 나와서 당첨금이 크게 쌓여 있었어요. "
                  if streak else "")
                 + (f"나머지 {len(recent_top)}개는 모두 {self.latest.date[:4]}년 회차로, 요즘 판매액이 계속 늘고 있다는 걸 보여 줘요."
                    if recent_top else "")],
                     Table(["회차", "추첨일", "판매액", "1등"],
                           [[self.cell(d), self.date_ko(d.date), eok(d.sales), f"{d.first.winners}명"] for d in top_sales], (2, 3))),
             Section("판매액이 늘면 무엇이 달라질까요?", [
                 "1등 당첨금은 판매액의 일정 비율로 정해져요. 판매액이 늘면 1등에게 돌아가는 전체 금액도 커져요.",
                 "하지만 판매량이 늘면 1등도 더 많이 나와서, 1인당 금액은 크게 늘지 않아요. "
                 "최근 1등 1인당 당첨금이 20억 원 안팎에 머무는 이유예요."])],
            "회차별 총판매액을 추첨 연도별로 더했어요. 50회 미만인 해(첫해와 올해)는 최대·최소 비교에서 뺐어요.",
            ["top-prizes", "calculator"])
