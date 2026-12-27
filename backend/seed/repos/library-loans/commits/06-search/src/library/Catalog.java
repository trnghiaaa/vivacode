package library;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/** The books the library owns and how many copies are on the shelf. */
public class Catalog {
    private final Map<String, Book> books = new HashMap<>();
    private final Map<String, Integer> onShelf = new HashMap<>();

    public void addBook(Book book) {
        if (book.copies() <= 0) {
            throw new IllegalArgumentException("a book needs at least one copy");
        }
        Book known = books.get(book.isbn());
        int copies = known == null ? book.copies() : known.copies() + book.copies();
        books.put(book.isbn(), new Book(book.isbn(), book.title(), book.writer(), copies));
        onShelf.merge(book.isbn(), book.copies(), Integer::sum);
    }

    public Book find(String isbn) {
        return books.get(isbn);
    }

    public int copiesOnShelf(String isbn) {
        return onShelf.getOrDefault(isbn, 0);
    }

    public boolean takeCopy(String isbn) {
        int left = copiesOnShelf(isbn);
        if (left == 0) {
            return false;
        }
        onShelf.put(isbn, left - 1);
        return true;
    }

    public void putBack(String isbn) {
        Book book = books.get(isbn);
        if (book == null || copiesOnShelf(isbn) >= book.copies()) {
            throw new IllegalStateException("no copy of this book is on loan");
        }
        onShelf.merge(isbn, 1, Integer::sum);
    }

    public List<Book> search(String query) {
        String wanted = query.trim().toLowerCase(Locale.ROOT);
        List<Book> found = new ArrayList<>();
        if (wanted.isEmpty()) {
            return found;
        }
        for (Book book : books.values()) {
            boolean inTitle = book.title().toLowerCase(Locale.ROOT).contains(wanted);
            boolean inWriter = book.writer().toLowerCase(Locale.ROOT).contains(wanted);
            if (inTitle || inWriter || book.isbn().equals(wanted)) {
                found.add(book);
            }
        }
        found.sort(Comparator.comparing(Book::title));
        return found;
    }
}
