/* Gift tax calculator. Rules come from RULES.gift (src/rules.json); scripts/build.py mirrors the same math. */
const GIFT = Object.freeze({ ...RULES.gift, params: { amount: "amount", relation: "rel" } });

class GiftTax {
  static bracketOf(base) { return GIFT.brackets.find((b) => b.upTo === null || base <= b.upTo); }
  static bracketTax(base) { const b = GiftTax.bracketOf(base); return Math.max(0, base * b.rate - b.progressive); }

  /** Step-by-step result so the page can show where every won comes from. */
  static compute({ amount, relation, prior = 0, marriage = false, onTime = true }) {
    const rel = GIFT.relations.find((r) => r.key === relation);
    const marriageDeduction = marriage && rel.marriageBirth ? Math.min(GIFT.marriageBirth.limit, amount) : 0;
    const deduction = rel.deduction + marriageDeduction;
    const base = Math.max(0, amount + prior - deduction);
    const computed = GiftTax.bracketTax(base) - GiftTax.bracketTax(Math.max(0, prior - deduction));
    const skip = GIFT.skipGeneration;
    const skipRate = rel.skipGeneration ? (rel.minor && amount > skip.minorOver ? skip.minorRate : skip.rate) : 0;
    const surcharge = computed * skipRate;
    const credit = onTime ? (computed + surcharge) * GIFT.filingCredit : 0;
    const tax = Math.floor(computed + surcharge - credit);
    return { rel, amount, prior, deduction, marriageDeduction, base, rate: GiftTax.bracketOf(base).rate,
      computed, skipRate, surcharge, credit, tax, net: amount - tax };
  }
}

class GiftPage {
  constructor() {
    const q = new URLSearchParams(location.search);
    this.relation = GIFT.relations.some((r) => r.key === q.get(GIFT.params.relation)) ? q.get(GIFT.params.relation) : GIFT.relations[1].key;
    Money.fromQuery("amount", GIFT.params.amount);
    renderSeg("relations", GIFT.relations.map((r) => ({ ...r, label: r.label })), (r) => r.key === this.relation,
      (r) => { this.relation = r.key; this.update(); });
    ["amount", "prior"].forEach((id) => Money.bind(id, () => this.update()));
    ["marriage", "on-time"].forEach((id) => $(id).addEventListener("change", () => this.update()));
    Money.presets("presets", "amount", () => this.update());
    Share.bind($("share-result"), () => {
      const r = this.result;
      return { text: `${r.rel.label}에게 ${won(r.amount)}을 주면 증여세는 ${won(r.tax)}, 받는 돈은 ${won(r.net)}이에요.`,
        url: Share.pageUrl(`?${GIFT.params.amount}=${r.amount}&${GIFT.params.relation}=${r.rel.key}`) };
    });
    this.update();
  }
  update() {
    const rel = GIFT.relations.find((r) => r.key === this.relation);
    $("marriage").disabled = !rel.marriageBirth;
    if (!rel.marriageBirth) $("marriage").checked = false;
    const r = this.result = GiftTax.compute({ amount: Money.read("amount"), relation: this.relation, prior: Money.read("prior"),
      marriage: $("marriage").checked, onTime: $("on-time").checked });
    $("out-deduction").textContent = won(r.deduction);
    $("out-tax").textContent = won(r.tax);
    $("out-net").textContent = won(r.net);
    const pct = (x) => `${Math.round(x * 100)}%`;
    const rows = [
      ["증여하는 금액", won(r.amount)],
      ...(r.prior ? [[`${GIFT.periodYears}년 안에 이미 준 금액`, won(r.prior)]] : []),
      [`공제 (${r.rel.label})`, `− ${won(r.deduction - r.marriageDeduction)}`],
      ...(r.marriageDeduction ? [["혼인·출산 공제", `− ${won(r.marriageDeduction)}`]] : []),
      ["세금을 매기는 금액", won(r.base)],
      [`세금 (세율 ${pct(r.rate)}, 누진공제 반영)`, won(r.computed)],
      ...(r.surcharge ? [[`세대를 건너뛴 증여 할증 ${pct(r.skipRate)}`, `+ ${won(r.surcharge)}`]] : []),
      ...(r.credit ? [[`기한 내 신고 공제 ${pct(GIFT.filingCredit)}`, `− ${won(r.credit)}`]] : []),
      ["낼 세금", won(r.tax)],
    ];
    $("breakdown").replaceChildren(el("tbody", {}, rows.map(([k, v]) => el("tr", {}, [el("td", { text: k }), el("td", { class: "num", text: v })]))));
  }
}

new GiftPage();
