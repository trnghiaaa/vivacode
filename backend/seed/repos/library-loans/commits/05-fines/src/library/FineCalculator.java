package library;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.temporal.ChronoUnit;

/** Works out the fine for a book returned late. */
public class FineCalculator {
    private static final BigDecimal PER_DAY = new BigDecimal("0.50");

    public BigDecimal fineFor(LocalDate dueDate, LocalDate returned) {
        long days = ChronoUnit.DAYS.between(dueDate, returned);
        if (days <= 0) {
            return BigDecimal.ZERO;
        }
        return PER_DAY.multiply(BigDecimal.valueOf(days));
    }
}
