package library;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;

/** Lends books to members and takes them back. */
public class LoanService {
    static final int LOAN_DAYS = 14;

    private final Catalog catalog;
    private final List<Loan> loans = new ArrayList<>();

    public LoanService(Catalog catalog) {
        this.catalog = catalog;
    }

    public Loan borrow(Member member, String isbn, LocalDate today) {
        String problem = member.borrowProblem();
        if (problem != null) {
            throw new IllegalStateException(problem);
        }
        if (!catalog.takeCopy(isbn)) {
            throw new IllegalStateException("no copy on the shelf");
        }
        Loan loan = new Loan(isbn, member.getId(), today.plusDays(LOAN_DAYS));
        loans.add(loan);
        member.loanOpened();
        return loan;
    }

    public void returnBook(Member member, Loan loan, LocalDate today) {
        if (!loans.remove(loan)) {
            throw new IllegalArgumentException("this loan is already closed");
        }
        catalog.putBack(loan.isbn);
        member.loanClosed();
    }

    public List<Loan> overdue(LocalDate today) {
        List<Loan> late = new ArrayList<>();
        for (Loan loan : loans) {
            if (loan.dueDate.isBefore(today)) {
                late.add(loan);
            }
        }
        late.sort((a, b) -> a.dueDate.compareTo(b.dueDate));
        return late;
    }
}
