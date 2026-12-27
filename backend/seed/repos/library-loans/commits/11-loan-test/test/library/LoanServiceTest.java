package library;

import java.time.LocalDate;

/** Run with `java -ea library.LoanServiceTest`. */
public class LoanServiceTest {
    public static void main(String[] args) {
        Catalog catalog = new Catalog();
        catalog.addBook(new Book("111", "Clean Code", "Martin", 1));
        ReservationQueue reservations = new ReservationQueue();
        LoanService service = new LoanService(catalog, new FineCalculator(), reservations);
        Member member = new Member("m1", false);
        LocalDate monday = LocalDate.of(2026, 11, 2);

        Loan loan = service.borrow(member, "111", monday);
        assert catalog.copiesOnShelf("111") == 0;
        assert service.renew(loan, monday).equals(monday.plusDays(28));

        service.returnBook(member, loan, monday.plusDays(30));
        assert catalog.copiesOnShelf("111") == 1;
        assert member.getDebt().toString().equals("1.00");
    }
}
