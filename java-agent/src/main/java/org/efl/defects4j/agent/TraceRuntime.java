package org.efl.defects4j.agent;

import java.io.BufferedOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayDeque;
import java.util.zip.Deflater;
import java.util.zip.GZIPOutputStream;

/**
 * Runtime of the injected probes (bootstrap class path). Events inside a test window form that test's trace.
 * Trace bytes go through a bounded buffer pool to one writer thread; RAM use is constant.
 *
 * Static initialisers run once per JVM. While a class initialiser runs its events are also recorded, and when a
 * later test first executes a point of that class the recorded events are inserted just before that point, which
 * is where a fresh JVM would (approximately) have run the initialiser.
 */
public final class TraceRuntime {
    private static final int BUFFER = 1 << 20;
    private static final int MAX_RECORD = 1 << 20;
    private static final Object LOCK = new Object();

    private static int[] classOf;
    private static int[] touched;
    private static int[][] record;
    private static int[] recordLength;
    private static boolean[] recorded;
    private static boolean[] coverage;
    private static int[] stack = new int[256];
    private static int depth;
    private static Thread initialiserThread;
    private static int idWidth;
    private static long eventCap, byteLimit;

    private static File directory;
    private static boolean active;
    private static int serial;
    private static int testIndex;
    private static long events, written, replayed, outside;
    private static boolean[] outsideCoverage;
    private static boolean truncated;
    private static byte[] buffer;
    private static int position;
    private static Writer writer;

    private TraceRuntime() {}

    public static void configure(File outputDirectory, int[] owners, int classes, long cap, long limit)
            throws Exception {
        if (!outputDirectory.isDirectory() && !outputDirectory.mkdirs()) {
            throw new IOException("Cannot create trace directory: " + outputDirectory);
        }
        directory = outputDirectory;
        classOf = owners;
        touched = new int[classes];
        record = new int[classes][];
        recordLength = new int[classes];
        recorded = new boolean[classes];
        coverage = new boolean[owners.length];
        outsideCoverage = new boolean[owners.length];
        idWidth = owners.length - 1 < 65536 ? 2 : 4;
        eventCap = cap;
        byteLimit = limit;
        writer = new Writer(outputDirectory);
        buffer = writer.take();
        writer.setDaemon(true);
        writer.start();
    }

    public static void hit(int id) {
        synchronized (LOCK) {
            if (depth > 0 && Thread.currentThread() == initialiserThread) append(stack[depth - 1], id);
            if (!active) {
                outside++;
                outsideCoverage[id] = true;
                return;
            }
            emit(id);
        }
    }

    private static void emit(int id) {
        int c = classOf[id];
        if (touched[c] != serial) touch(c);
        events++;
        coverage[id] = true;
        if (truncated) return;
        if ((eventCap > 0 && written >= eventCap) || writer.overLimit) {
            truncated = true;
            return;
        }
        written++;
        byte[] b = buffer;
        int p = position;
        b[p++] = (byte) id;
        b[p++] = (byte) (id >> 8);
        if (idWidth == 4) {
            b[p++] = (byte) (id >> 16);
            b[p++] = (byte) (id >> 24);
        }
        position = p;
        if (p == BUFFER) {
            buffer = null;
            writer.put(new Chunk(b, p, null));
            buffer = writer.take();
            position = 0;
        }
    }

    private static void touch(int c) {
        touched[c] = serial;
        if (!recorded[c]) return;
        int[] values = record[c];
        int n = recordLength[c];
        for (int i = 0; i < n; i++) {
            int v = values[i];
            if (v > 0) {
                replayed++;
                emit(v);
            } else if (touched[-v - 1] != serial) {
                touch(-v - 1);
            }
        }
    }

    private static void append(int c, int value) {
        int[] values = record[c];
        if (values == null) return;
        int n = recordLength[c];
        if (n == MAX_RECORD) {
            record[c] = null;
            agentError("initialiser record limit reached, class index " + c);
            return;
        }
        if (n == values.length) record[c] = values = java.util.Arrays.copyOf(values, n * 2);
        values[n] = value;
        recordLength[c] = n + 1;
    }

    public static void clinitEnter(int c) {
        synchronized (LOCK) {
            touched[c] = serial;
            Thread current = Thread.currentThread();
            if (depth > 0 && current != initialiserThread) {
                agentError("concurrent class initialisation, class index " + c + " is not replayed");
                return;
            }
            if (depth > 0) append(stack[depth - 1], -c - 1);
            if (depth == stack.length || recorded[c] || record[c] != null) return; // second loader of the same class
            initialiserThread = current;
            record[c] = new int[64];
            recordLength[c] = 0;
            stack[depth++] = c;
        }
    }

    public static void clinitExit(int c) {
        synchronized (LOCK) {
            if (depth > 0 && Thread.currentThread() == initialiserThread && stack[depth - 1] == c) {
                depth--;
                recorded[c] = record[c] != null;
            }
        }
    }

    public static void beginTest(int index) {
        synchronized (LOCK) {
            testIndex = index;
            serial++;
            events = written = replayed = 0;
            truncated = false;
            java.util.Arrays.fill(coverage, false);
            active = true;
        }
    }

    public static void endTest() {
        synchronized (LOCK) {
            if (!active) return;
            active = false;
            byte[] full = buffer;
            buffer = null;
            byte[] bits = bits(coverage);
            String why = truncated ? (writer.overLimit ? "disk_guard" : "trace_cap") : "-";
            writer.put(new Chunk(full, position, new End(testIndex, events, written, replayed, why, bits)));
            buffer = writer.take();
            position = 0;
        }
    }

    /** Waits until everything is on disk; called by the runner after the last test. */
    public static void finish() {
        synchronized (LOCK) {
            active = false;
            try (FileOutputStream out = new FileOutputStream(new File(directory, "outside.bin"))) {
                out.write(bits(outsideCoverage));
            } catch (IOException error) {
                agentError("outside.bin: " + error);
            }
            log("outside_events\t" + outside);
            writer.put(new Chunk(null, 0, null));
        }
        boolean done = false;
        while (!done) {
            try {
                writer.join();
                done = true;
            } catch (InterruptedException retry) {
                // keep waiting
            }
        }
    }

    private static byte[] bits(boolean[] values) {
        byte[] result = new byte[(values.length + 7) / 8];
        for (int i = 0; i < values.length; i++) if (values[i]) result[i >> 3] |= (byte) (1 << (i & 7));
        return result;
    }

    public static void agentError(String message) { log("error\t" + message); }

    private static void log(String message) {
        try (FileOutputStream out = new FileOutputStream(new File(directory, "agent.log"), true)) {
            out.write((message + "\n").getBytes(StandardCharsets.UTF_8));
        } catch (IOException ignored) {
            // nothing left to report to
        }
    }

    static final class End {
        final int index;
        final long events, written, replayed;
        final String truncated;
        final byte[] coverage;
        End(int index, long events, long written, long replayed, String truncated, byte[] coverage) {
            this.index = index; this.events = events; this.written = written; this.replayed = replayed;
            this.truncated = truncated; this.coverage = coverage;
        }
    }

    static final class Chunk {
        final byte[] data;
        final int length;
        final End end;
        Chunk(byte[] data, int length, End end) { this.data = data; this.length = length; this.end = end; }
    }

    static final class Counting extends OutputStream {
        private final OutputStream out;
        long count;
        Counting(OutputStream out) { this.out = out; }
        @Override public void write(int b) throws IOException { out.write(b); count++; }
        @Override public void write(byte[] b, int off, int len) throws IOException { out.write(b, off, len); count += len; }
        @Override public void flush() throws IOException { out.flush(); }
    }

    static final class Gzip extends GZIPOutputStream {
        Gzip(OutputStream out) throws IOException { super(out, 1 << 16); def.setLevel(Deflater.BEST_SPEED); }
        void end() throws IOException { finish(); def.end(); }
    }

    static final class Writer extends Thread {
        private final ArrayDeque<Chunk> queue = new ArrayDeque<Chunk>();
        private final ArrayDeque<byte[]> pool = new ArrayDeque<byte[]>();
        private final Counting out;
        private final OutputStream index, cover;
        private final MessageDigest digest;
        private Gzip gzip;
        private long offset;
        volatile boolean overLimit;

        Writer(File directory) throws Exception {
            super("efl-trace-writer");
            for (int i = 0; i < 8; i++) pool.add(new byte[BUFFER]);
            out = new Counting(new BufferedOutputStream(new FileOutputStream(new File(directory, "trace.bin.gz")), 1 << 18));
            index = new FileOutputStream(new File(directory, "index.tsv"));
            cover = new FileOutputStream(new File(directory, "coverage.bin"));
            digest = MessageDigest.getInstance("SHA-256");
        }

        synchronized byte[] take() {
            boolean interrupted = false;
            while (pool.isEmpty()) {
                try {
                    wait();
                } catch (InterruptedException e) {
                    interrupted = true;
                }
            }
            if (interrupted) Thread.currentThread().interrupt();
            return pool.poll();
        }

        synchronized void put(Chunk chunk) { queue.add(chunk); notifyAll(); }

        private synchronized Chunk next() {
            while (queue.isEmpty()) {
                try {
                    wait();
                } catch (InterruptedException e) {
                    // the writer is never cancelled
                }
            }
            return queue.poll();
        }

        private synchronized void release(byte[] data) { pool.add(data); notifyAll(); }

        @Override public void run() {
            try {
                while (true) {
                    Chunk chunk = next();
                    if (chunk.data == null) break;
                    if (gzip == null) gzip = new Gzip(out);
                    gzip.write(chunk.data, 0, chunk.length);
                    digest.update(chunk.data, 0, chunk.length);
                    release(chunk.data);
                    if (byteLimit > 0 && out.count > byteLimit) overLimit = true;
                    if (chunk.end != null) {
                        gzip.end();
                        gzip = null;
                        out.flush();
                        cover.write(chunk.end.coverage);
                        StringBuilder hex = new StringBuilder();
                        for (byte b : digest.digest()) hex.append(String.format("%02x", b & 0xff));
                        End e = chunk.end;
                        index.write((e.index + "\t" + offset + "\t" + (out.count - offset) + "\t" + e.events + "\t"
                                + e.written + "\t" + e.replayed + "\t" + e.truncated + "\t" + hex + "\n")
                                .getBytes(StandardCharsets.UTF_8));
                        offset = out.count;
                    }
                }
                out.flush();
            } catch (Throwable error) {
                agentError("trace writer failed: " + error);
                Runtime.getRuntime().halt(98);
            }
        }
    }
}
