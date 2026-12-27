package library;

import java.math.BigDecimal;
import java.time.DayOfWeek;
import java.time.LocalDate;

/** Works out the fine for a book returned late. */
public class FineCalculator {
    private static final BigDecimal PER_DAY = new BigDecimal("0.50");
    private static final BigDecimal PER_DAY_AFTER_A_WEEK = new BigDecimal("1.00");
    private static final BigDecimal MAX_FINE = new BigDecimal("15.00");

    public BigDecimal fineFor(LocalDate dueDate, LocalDate returned) {
        int days = openDaysBetween(dueDate, returned);
        if (days <= 0) {
            return BigDecimal.ZERO;
        }
        int firstWeek = Math.min(days, 7);
        BigDecimal fine = PER_DAY.multiply(BigDecimal.valueOf(firstWeek));
        fine = fine.add(PER_DAY_AFTER_A_WEEK.multiply(BigDecimal.valueOf(days - firstWeek)));
        return fine.min(MAX_FINE);
    }

    int openDaysBetween(LocalDate dueDate, LocalDate returned) {
        int days = 0;
        LocalDate day = dueDate.plusDays(1);
        while (!day.isAfter(returned)) {
            if (day.getDayOfWeek() != DayOfWeek.SUNDAY) {
                days++;
            }
            day = day.plusDays(1);
        }
        return days;
    }
}
