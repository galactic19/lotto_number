/* Loan prepayment calculator. Rules come from RULES.loan / RULES.deposit (src/rules.json); scripts/build.py mirrors the math. */
const LOAN = Object.freeze({ ...RULES.loan, monthsPerYear: 12, params: { balance: "balance", prepay: "prepay" } });

class Loan {
  static annuityPayment(balance, r, months) { return r === 0 ? balance / months : balance * r / (1 - (1 + r) ** -months); }

  /** Month-by-month payoff: annuity pays a fixed `payment`, equal-principal a fixed `principalPart` plus interest. */
  static simulate(balance, r, method, { payment = 0, principalPart = 0 } = {}) {
    let months = 0, total = 0, first = 0;
    while (balance > 0.5 && months < LOAN.maxMonths) {
      const interest = balance * r;
      const principal = Math.min(method === "annuity" ? payment - interest : principalPart, balance);
      if (months === 0) first = principal + interest;
      balance -= principal; total += interest; months += 1;
    }
    return { months, interest: total, firstPayment: first };
  }

  /** keep = "term": same end date, smaller payments; keep = "payment": same payment, finishes sooner. */
  static plan({ balance, rate, months, method, prepay = 0, keep = "term" }) {
    const r = rate / LOAN.monthsPerYear, rest = Math.max(0, balance - prepay);
    const basis = keep === "term" ? rest : balance;
    if (method === "annuity") return Loan.simulate(rest, r, method, { payment: rest ? Loan.annuityPayment(basis, r, months) : 0 });
    return Loan.simulate(rest, r, method, { principalPart: basis / months });
  }

  static fee(prepay, feeRate, elapsed) {
    return Math.floor(prepay * feeRate * Math.max(0, LOAN.feeWindowMonths - elapsed) / LOAN.feeWindowMonths);
  }
}

const years = (m) => [[Math.floor(m / 12), "년"], [m % 12, "개월"]].filter(([v]) => v).map(([v, u]) => `${v}${u}`).join(" ");

class LoanPage {
  constructor() {
    Money.fromQuery("balance", LOAN.params.balance);
    Money.fromQuery("prepay", LOAN.params.prepay);
    this.method = LOAN.methods[0].key;
    renderSeg("methods", LOAN.methods, (o) => o.key === this.method, (o) => { this.method = o.key; this.update(); });
    ["balance", "prepay"].forEach((id) => Money.bind(id, () => this.update()));
    Money.presets("presets", "prepay", () => this.update());
    $("presets").addEventListener("click", (e) => {             // "잔액 전부" follows whatever balance is typed
      if (e.target.closest("[data-all]")) { Money.write("prepay", Money.read("balance")); this.update(); }
    });
    ["rate", "years", "elapsed", "fee-rate"].forEach((id) => $(id).addEventListener("input", () => this.update()));
    Share.bind($("share-result"), () => {
      const r = this.result;
      return { text: `대출 ${won(r.balance)} 중 ${won(r.prepay)}을 미리 갚으면 이자를 최대 ${won(r.savedFast)} 아껴요.`,
        url: Share.pageUrl(`?${LOAN.params.balance}=${r.balance}&${LOAN.params.prepay}=${r.prepay}`) };
    });
    this.update();
  }
  update() {
    const balance = Money.read("balance"), prepay = Math.min(Money.read("prepay"), balance);
    const rate = (Number($("rate").value) || 0) / 100, months = Math.max(1, Math.round((Number($("years").value) || 0) * 12));
    const base = { balance, rate, months, method: this.method };
    const before = Loan.plan(base), term = Loan.plan({ ...base, prepay, keep: "term" }), fast = Loan.plan({ ...base, prepay, keep: "payment" });
    const fee = Loan.fee(prepay, (Number($("fee-rate").value) || 0) / 100, Number($("elapsed").value) || 0);
    const r = this.result = { balance, prepay, savedTerm: Math.round(before.interest - term.interest), savedFast: Math.round(before.interest - fast.interest) };
    $("out-before").textContent = `${won(before.firstPayment)} · 이자 ${won(before.interest)}`;
    const done = "상환 끝";
    $("out-term").textContent = `${term.months ? won(term.firstPayment) : done} · 이자 ${won(r.savedTerm)} 절약`;
    $("out-fast").textContent = `${fast.months ? `남은 기간 ${years(fast.months)}` : done} · 이자 ${won(r.savedFast)} 절약`;
    $("out-fee").textContent = won(fee);
    const afterTax = RULES.deposit.defaultRate * (1 - RULES.deposit.interestTax);
    const pct = (x) => `${(x * 100).toFixed(2).replace(/\.?0+$/, "")}%`;
    $("verdict").textContent = rate > afterTax
      ? `대출 금리(연 ${pct(rate)})가 예금 세후 금리(연 ${pct(afterTax)})보다 높아서, 예금보다 갚는 쪽이 이득이에요.`
      : `대출 금리(연 ${pct(rate)})가 예금 세후 금리(연 ${pct(afterTax)})보다 낮아서, 서둘러 갚을 이유는 크지 않아요.`;
  }
}

new LoanPage();
