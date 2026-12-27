package library;

import java.math.BigDecimal;

/** A library member and what they still owe. */
public class Member {
    public static final BigDecimal MAX_DEBT = new BigDecimal("10.00");

    private final String id;
    private final boolean staff;
    private BigDecimal debt = BigDecimal.ZERO;
    private int openLoans;

    public Member(String id, boolean staff) {
        this.id = id;
        this.staff = staff;
    }

    public String getId() {
        return id;
    }

    public BigDecimal getDebt() {
        return debt;
    }

    public int loanLimit() {
        return staff ? 10 : 5;
    }

    public String borrowProblem() {
        if (debt.compareTo(MAX_DEBT) > 0) {
            return "unpaid fines";
        }
        if (openLoans >= loanLimit()) {
            return "too many loans";
        }
        return null;
    }

    public void loanOpened() {
        openLoans++;
    }

    public void loanClosed() {
        openLoans--;
    }

    public void charge(BigDecimal fine) {
        debt = debt.add(fine);
    }

    public BigDecimal pay(BigDecimal amount) {
        if (amount.signum() <= 0) {
            throw new IllegalArgumentException("amount must be positive");
        }
        BigDecimal used = amount.min(debt);
        debt = debt.subtract(used);
        return amount.subtract(used);
    }
}
