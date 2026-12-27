package library;

import java.time.LocalDate;

/** One copy of a book lent to one member. */
public class Loan {
    final String isbn;
    final String memberId;
    LocalDate dueDate;
    int renewals;

    Loan(String isbn, String memberId, LocalDate dueDate) {
        this.isbn = isbn;
        this.memberId = memberId;
        this.dueDate = dueDate;
    }
}
