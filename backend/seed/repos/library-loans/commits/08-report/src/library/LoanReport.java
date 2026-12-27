package library;

import java.util.List;

/** Text for the desk's daily report. */
public class LoanReport {
    public String title(int count) {
        if (count == 1) {
            return "1 book is overdue";
        }
        return count + " books are overdue";
    }

    public String lines(List<Loan> overdue) {
        StringBuilder text = new StringBuilder();
        for (Loan loan : overdue) {
            text.append(loan.isbn).append(" due ").append(loan.dueDate).append('\n');
        }
        return text.toString();
    }
}
