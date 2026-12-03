package org.efl.defects4j.tools;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.io.PrintStream;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;
import org.junit.runner.Description;
import org.junit.runner.JUnitCore;
import org.junit.runner.Request;
import org.junit.runner.Result;
import org.junit.runner.manipulation.Filter;
import org.junit.runner.notification.Failure;
import org.junit.runner.notification.RunListener;

/**
 * Runs one JUnit test class in this JVM and reports every test as it starts and ends.
 * Arguments: class, event file, file with display names to skip or "-", file with display names to run or "-".
 */
public final class TestRunner extends RunListener {
    private final FileOutputStream events;
    private final Method begin, end, finish;
    private final Map<String, Integer> occurrences = new HashMap<String, Integer>();
    private int index;
    private long started;
    private String status;
    private Throwable cause;
    private boolean open;

    private TestRunner(File file) throws Exception {
        events = new FileOutputStream(file);
        Method b = null, e = null, f = null;
        try {
            Class<?> runtime = Class.forName("org.efl.defects4j.agent.TraceRuntime", true, null);
            b = runtime.getMethod("beginTest", int.class);
            e = runtime.getMethod("endTest");
            f = runtime.getMethod("finish");
        } catch (ClassNotFoundException plainRun) {
            // no agent: status-only run
        }
        begin = b;
        end = e;
        finish = f;
    }

    public static void main(String[] args) throws Exception {
        TestRunner runner = new TestRunner(new File(args[1]));
        final Set<String> skip = "-".equals(args[2]) ? null : names(args[2]);
        final Set<String> only = "-".equals(args[3]) ? null : names(args[3]);
        PrintStream sink = new PrintStream(new OutputStream() {
            @Override public void write(int b) {}
            @Override public void write(byte[] b, int off, int len) {}
        });
        System.setOut(sink);
        System.setErr(sink);
        int code = 0;
        try {
            Class<?> type = Class.forName(args[0], false, ClassLoader.getSystemClassLoader());
            Request request = Request.aClass(type);
            if (skip != null || only != null) {
                request = request.filterWith(new Filter() {
                    @Override public boolean shouldRun(Description d) {
                        if (d.isTest()) {
                            return (skip == null || !skip.contains(d.getDisplayName()))
                                    && (only == null || only.contains(d.getDisplayName()));
                        }
                        for (Description child : d.getChildren()) if (shouldRun(child)) return true;
                        return false;
                    }
                    @Override public String describe() { return "efl"; }
                });
            }
            JUnitCore core = new JUnitCore();
            core.addListener(runner);
            runner.plan(request.getRunner().getDescription());
            Result result = core.run(request);
            runner.write("Z", Integer.toString(result.getRunCount()));
        } catch (Throwable error) {
            runner.write("X", clean(error.toString()));
            code = 3;
        }
        if (runner.finish != null) runner.finish.invoke(null);
        runner.events.close();
        Runtime.getRuntime().halt(code);
    }

    private static Set<String> names(String file) throws IOException {
        return new HashSet<String>(Files.readAllLines(new File(file).toPath(), StandardCharsets.UTF_8));
    }

    private void plan(Description d) throws Exception {
        if (d.isTest()) write("P", clean(d.getDisplayName()));
        for (Description child : d.getChildren()) plan(child);
    }

    @Override public void testStarted(Description d) throws Exception {
        if (open) close();
        status = "T";
        cause = null;
        open = true;
        String name = clean(d.getDisplayName());
        int n = occurrences.containsKey(name) ? occurrences.get(name) + 1 : 1;
        occurrences.put(name, n);
        write("S", index + "\t" + n + "\t" + name);
        started = System.nanoTime();
        call(begin, index);
    }

    @Override public void testFinished(Description d) throws Exception { close(); }

    private void close() throws Exception {
        if (!open) return;
        open = false;
        call(end);
        String type = cause == null ? "-" : cause.getClass().getName();
        String message = cause == null ? "-" : clean(String.valueOf(cause.getMessage()));
        write("E", index + "\t" + status + "\t" + (System.nanoTime() - started) / 1000000 + "\t" + type + "\t" + message);
        index++;
    }

    @Override public void testFailure(Failure f) throws Exception {
        if (f.getDescription().isTest() && open) {
            if (!"F".equals(status)) {
                status = "F";
                cause = f.getException();
            }
        } else {
            write("C", clean(f.getDescription().getDisplayName()) + "\t" + clean(String.valueOf(f.getException())));
        }
    }

    @Override public void testAssumptionFailure(Failure f) {
        if (open && "T".equals(status)) {
            status = "S";
            cause = f.getException();
        }
    }

    @Override public void testIgnored(Description d) throws Exception { write("I", clean(d.getDisplayName())); }

    private static void call(Method method, Object... args) throws Exception {
        if (method == null) return;
        try {
            method.invoke(null, args);
        } catch (InvocationTargetException error) {
            throw new IllegalStateException(error);
        }
    }

    private static String clean(String value) {
        StringBuilder out = new StringBuilder();
        for (int i = 0; i < value.length() && i < 2000; i++) {
            char ch = value.charAt(i);
            if (ch < 32 || ch == 127 || Character.isSurrogate(ch)) out.append(String.format("\\u%04x", (int) ch));
            else out.append(ch);
        }
        return out.toString();
    }

    private void write(String kind, String value) throws IOException {
        events.write((kind + "\t" + value + "\n").getBytes(StandardCharsets.UTF_8));
    }
}
