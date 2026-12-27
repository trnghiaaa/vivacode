package library;

/** One title in the library, with the number of copies it owns. */
public record Book(String isbn, String title, String writer, int copies) {
}
