/* Deposit interest calculator. Rules come from RULES.deposit (src/rules.json); scripts/build.py mirrors the math. */
const DEPOSIT = Object.freeze({ ...RULES.deposit, params: { amount: "amount", rate: "rate", months: "months" }, monthsPerYear: 12 });

class Deposit {
  static compute({ principal, rate, months, method }) {
    const interest = method === "monthly"
      ? principal * ((1 + rate / DEPOSIT.monthsPerYear) ** months - 1)
      : principal * rate * months / DEPOSIT.monthsPerYear;
    const tax = Math.floor(interest * DEPOSIT.interestTax);
    const gross = Math.floor(interest);
    const annual = Math.floor(interest * DEPOSIT.monthsPerYear / months);
    return { principal, rate, months, method, interest: gross, tax, net: gross - tax,
      monthlyNet: Math.floor((gross - tax) / months), annual, maturity: principal + gross - tax,
      comprehensive: annual > DEPOSIT.comprehensiveThreshold,
      banks: Math.ceil(principal / DEPOSIT.protectionLimit) };
  }
}

class DepositPage {
  constructor() {
    const q = new URLSearchParams(location.search);
    Money.fromQuery("amount", DEPOSIT.params.amount);
    const rate = Number(q.get(DEPOSIT.params.rate));
    $("rate").value = String(rate > 0 ? rate : DEPOSIT.defaultRate * 100);
    const months = Number(q.get(DEPOSIT.params.months));
    this.months = DEPOSIT.periods.includes(months) ? months : DEPOSIT.defaultMonths;
    this.method = DEPOSIT.methods[0].key;
    renderSeg("periods", DEPOSIT.periods.map((m) => ({ value: m, label: m % 12 ? `${m}개월` : `${m / 12}년` })),
      (o) => o.value === this.months, (o) => { this.months = o.value; this.update(); });
    renderSeg("methods", DEPOSIT.methods, (o) => o.key === this.method, (o) => { this.method = o.key; this.update(); });
    Money.bind("amount", () => this.update());
    Money.presets("presets", "amount", () => this.update());
    $("rate").addEventListener("input", () => this.update());
    Share.bind($("share-result"), () => {
      const r = this.result;
      return { text: `${won(r.principal)}을 연 ${r.rate * 100}%로 ${r.months}개월 예금하면 세금 떼고 이자 ${won(r.net)}, 한 달 평균 ${won(r.monthlyNet)}이에요.`,
        url: Share.pageUrl(`?${DEPOSIT.params.amount}=${r.principal}&${DEPOSIT.params.rate}=${r.rate * 100}&${DEPOSIT.params.months}=${r.months}`) };
    });
    this.update();
  }
  update() {
    const r = this.result = Deposit.compute({ principal: Money.read("amount"), rate: (Number($("rate").value) || 0) / 100,
      months: this.months, method: this.method });
    $("out-net").textContent = won(r.net);
    $("out-monthly").textContent = won(r.monthlyNet);
    $("out-maturity").textContent = won(r.maturity);
    const rows = [
      ["맡긴 돈", won(r.principal)],
      [`이자 (세전, ${DEPOSIT.methods.find((m) => m.key === r.method).label})`, won(r.interest)],
      [`이자소득세 ${Math.round(DEPOSIT.interestTax * 1000) / 10}% (${DEPOSIT.taxDetail})`, `− ${won(r.tax)}`],
      ["세후 이자", won(r.net)],
      ["만기에 받는 돈", won(r.maturity)],
    ];
    $("breakdown").replaceChildren(el("tbody", {}, rows.map(([k, v]) => el("tr", {}, [el("td", { text: k }), el("td", { class: "num", text: v })]))));
    const notes = [];
    if (r.comprehensive) notes.push(`1년 이자가 ${won(r.annual)}이라 ${won(DEPOSIT.comprehensiveThreshold)}을 넘어요. ${DEPOSIT.comprehensiveRule}.`);
    if (r.banks > 1) notes.push(`${DEPOSIT.protectionRule}. 모두 보호받으려면 금융회사 ${r.banks}곳 이상에 나눠 넣으세요.`);
    $("notes").hidden = !notes.length;
    $("notes").replaceChildren(...notes.map((t) => el("p", { text: t })));
  }
}

new DepositPage();
