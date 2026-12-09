import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.FileDescriptor;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.PrintStream;
import java.nio.charset.StandardCharsets;
import org.apache.jena.query.Dataset;
import org.apache.jena.query.QueryExecution;
import org.apache.jena.query.ResultSetFormatter;
import org.apache.jena.system.Txn;
import org.apache.jena.tdb2.TDB2Factory;

/**
 * One JVM for all of validate.py's SPARQL queries over the temporary TDB2 store (instead of one
 * tdb2.tdbquery JVM per query). Same Jena engine, same store, same SPARQL-JSON results.
 *
 * <p>Protocol (stdin/stdout, UTF-8): the query text, then a line {@code #--END-QUERY--}; the answer is
 * the SPARQL JSON results (or {@code {"error": "..."}}) followed by a line {@code #--END-RESULT--}.
 * Launched by validate.py as a single-file program: {@code java -cp "$JENA_HOME/lib/*" OpQueryServer.java <tdb-dir>}.
 */
public class OpQueryServer {
    static final String END_QUERY = "#--END-QUERY--";
    static final String END_RESULT = "#--END-RESULT--";

    static String jsonString(String s) {
        StringBuilder b = new StringBuilder("\"");
        for (char c : s.toCharArray()) {
            if (c == '"' || c == '\\') b.append('\\').append(c);
            else if (c < 0x20) b.append(String.format("\\u%04x", (int) c));
            else b.append(c);
        }
        return b.append('"').toString();
    }

    public static void main(String[] args) throws IOException {
        Dataset ds = TDB2Factory.connectDataset(args[0]);
        BufferedReader in = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        PrintStream out = new PrintStream(new FileOutputStream(FileDescriptor.out), false, StandardCharsets.UTF_8);
        StringBuilder q = new StringBuilder();
        String line;
        while ((line = in.readLine()) != null) {
            if (!line.equals(END_QUERY)) {
                q.append(line).append('\n');
                continue;
            }
            String text = q.toString();
            q.setLength(0);
            ByteArrayOutputStream buf = new ByteArrayOutputStream();
            try {
                Txn.executeRead(ds, () -> {
                    try (QueryExecution qe = QueryExecution.dataset(ds).query(text).build()) {
                        if (qe.getQuery().isAskType()) ResultSetFormatter.outputAsJSON(buf, qe.execAsk());
                        else ResultSetFormatter.outputAsJSON(buf, qe.execSelect());
                    }
                });
                out.write(buf.toByteArray());
            } catch (Exception e) {
                out.print("{\"error\": " + jsonString(e.toString()) + "}");
            }
            out.print("\n" + END_RESULT + "\n");
            out.flush();
        }
    }
}
