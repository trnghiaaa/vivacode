package library;

import java.util.ArrayDeque;
import java.util.Deque;
import java.util.HashMap;
import java.util.Map;

/** Who is waiting for each book, first come first served. */
public class ReservationQueue {
    private static final int MAX_WAITING = 20;

    private final Map<String, Deque<String>> waiting = new HashMap<>();

    public int reserve(String isbn, String memberId) {
        Deque<String> queue = waiting.computeIfAbsent(isbn, key -> new ArrayDeque<>());
        if (queue.contains(memberId)) {
            throw new IllegalStateException("already on the waiting list");
        }
        if (queue.size() >= MAX_WAITING) {
            throw new IllegalStateException("the waiting list is full");
        }
        queue.addLast(memberId);
        return queue.size();
    }

    public boolean cancel(String isbn, String memberId) {
        Deque<String> queue = waiting.get(isbn);
        if (queue == null || !queue.remove(memberId)) {
            return false;
        }
        if (queue.isEmpty()) {
            waiting.remove(isbn);
        }
        return true;
    }

    public boolean isWaitedFor(String isbn) {
        return waiting.containsKey(isbn);
    }
}
