package library;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;

/** Lends books to members and takes them back. */
public class LoanService {
    static final int LOAN_DAYS = 14;
    static final int MAX_RENEWALS = 2;

    private final Catalog catalog;
    private final FineCalculator fines;
    private final ReservationQueue reservations;
    private final List<Loan> loans = new ArrayList<>();

    public LoanService(Catalog catalog, FineCalculator fines, ReservationQueue reservations) {
        this.catalog = catalog;
        this.fines = fines;
        this.reservations = reservations;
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
        reservations.cancel(isbn, member.getId());
        return loan;
    }

    public void returnBook(Member member, Loan loan, LocalDate today) {
        if (!loans.remove(loan)) {
            throw new IllegalArgumentException("this loan is already closed");
        }
        catalog.putBack(loan.isbn);
        member.loanClosed();
        member.charge(fines.fineFor(loan.dueDate, today));
    }

    public LocalDate renew(Loan loan, LocalDate today) {
        if (loan.dueDate.isBefore(today)) {
            throw new IllegalStateException("an overdue loan cannot be renewed");
        }
        if (loan.renewals >= MAX_RENEWALS) {
            throw new IllegalStateException("renewed too many times");
        }
        if (reservations.isWaitedFor(loan.isbn)) {
            throw new IllegalStateException("another member is waiting for this book");
        }
        loan.renewals++;
        loan.dueDate = loan.dueDate.plusDays(LOAN_DAYS);
        return loan.dueDate;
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
