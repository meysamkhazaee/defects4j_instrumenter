package org.efl.defects4j.tools;

import java.io.BufferedWriter;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.OutputStreamWriter;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import org.objectweb.asm.ClassReader;
import org.objectweb.asm.ClassVisitor;
import org.objectweb.asm.Label;
import org.objectweb.asm.MethodVisitor;
import org.objectweb.asm.Opcodes;

/** Scans compiled production classes and creates deterministic line predicates. */
public final class ClassScanner {
    private ClassScanner() {}

    public static void main(String[] args) throws Exception {
        if (args.length != 5) {
            System.err.println("Usage: ClassScanner <bin-dirs-file> <class-filter-file|-> <source-roots-file> <mapping.tsv> <source_map.tsv>");
            System.exit(2);
        }
        List<File> roots = readFiles(new File(args[0]));
        Set<String> filter = "-".equals(args[1]) ? Collections.<String>emptySet() : readSet(new File(args[1]));
        List<String[]> sources = new ArrayList<String[]>();
        for (String line : Files.readAllLines(new File(args[2]).toPath(), StandardCharsets.UTF_8)) {
            if (!line.isEmpty()) sources.add(line.split("\t", -1)); // absolute directory, relative name
        }
        List<Row> rows = new ArrayList<Row>();
        for (File root : roots) {
            if (!root.isDirectory()) {
                continue;
            }
            Files.walk(root.toPath())
                    .filter(path -> path.toString().endsWith(".class"))
                    .sorted()
                    .forEach(path -> scan(root.toPath(), path, filter, sources, rows));
        }
        Collections.sort(rows);
        write(rows, new File(args[3]), new File(args[4]));
    }

    private static void scan(Path root, Path classFile, Set<String> filter, List<String[]> sources, List<Row> rows) {
        try (FileInputStream input = new FileInputStream(classFile.toFile())) {
            ClassReader reader = new ClassReader(input);
            final String internalName = reader.getClassName();
            final String dotted = internalName.replace('/', '.');
            if (!filter.isEmpty() && !matches(filter, dotted)) {
                return;
            }
            reader.accept(new ClassVisitor(Opcodes.ASM6) {
                String sourceFile;
                @Override public void visitSource(String source, String debug) { sourceFile = source; }
                @Override public MethodVisitor visitMethod(int access, String name, String descriptor, String signature, String[] exceptions) {
                    if ((access & (Opcodes.ACC_ABSTRACT | Opcodes.ACC_NATIVE)) != 0) {
                        return null;
                    }
                    // access and bridge methods carry the class or a foreign line; lambda bodies are real code
                    if ((access & Opcodes.ACC_SYNTHETIC) != 0 && !name.startsWith("lambda$")) return null;
                    return new MethodVisitor(Opcodes.ASM6) {
                        final Set<Integer> seen = new HashSet<Integer>();
                        @Override public void visitLineNumber(int line, Label start) {
                            if (line <= 0 || !seen.add(Integer.valueOf(line))) {
                                return;
                            }
                            String packagePath = internalName.contains("/")
                                    ? internalName.substring(0, internalName.lastIndexOf('/') + 1) : "";
                            String source = sourceFile == null ? simpleName(internalName) + ".java" : sourceFile;
                            String file = packagePath + source;
                            for (String[] candidate : sources) {
                                if (new File(candidate[0], packagePath + source).isFile()) {
                                    file = candidate[1].isEmpty() ? file : candidate[1] + "/" + file;
                                    break;
                                }
                            }
                            rows.add(new Row(internalName, name, descriptor, line, file));
                        }
                    };
                }
            }, ClassReader.SKIP_FRAMES);
        } catch (IOException error) {
            throw new RuntimeException("Cannot scan " + classFile + ": " + error, error);
        }
    }

    private static boolean matches(Set<String> filter, String className) {
        if (filter.contains(className)) {
            return true;
        }
        int dollar = className.indexOf('$');
        return dollar > 0 && filter.contains(className.substring(0, dollar));
    }

    private static String simpleName(String internalName) {
        int slash = internalName.lastIndexOf('/');
        String value = slash >= 0 ? internalName.substring(slash + 1) : internalName;
        int dollar = value.indexOf('$');
        return dollar > 0 ? value.substring(0, dollar) : value;
    }

    private static void write(List<Row> rows, File mapping, File sourceMap) throws IOException {
        try (BufferedWriter map = writer(mapping); BufferedWriter table = writer(sourceMap)) {
            table.write("id\tfile\tline\tcolumn\tfunction\tkind\n");
            int id = 1;
            Row previous = null;
            for (Row row : rows) {
                if (previous != null && previous.compareTo(row) == 0) continue; // same class in two output directories
                previous = row;
                map.write(id + "\t" + row.className + "\t" + row.method + "\t" + row.descriptor + "\t" + row.line + "\n");
                table.write(id + "\t" + row.file + "\t" + row.line + "\t0\t"
                        + row.className.replace('/', '.') + "#" + row.method + row.descriptor + "\tline\n");
                id++;
            }
        }
    }

    private static BufferedWriter writer(File file) throws IOException {
        return new BufferedWriter(new OutputStreamWriter(new FileOutputStream(file), StandardCharsets.UTF_8));
    }

    private static List<File> readFiles(File file) throws IOException {
        List<File> result = new ArrayList<File>();
        for (String line : Files.readAllLines(file.toPath(), StandardCharsets.UTF_8)) {
            if (!line.trim().isEmpty()) result.add(new File(line.trim()));
        }
        return result;
    }

    private static Set<String> readSet(File file) throws IOException {
        Set<String> result = new HashSet<String>();
        for (String line : Files.readAllLines(file.toPath(), StandardCharsets.UTF_8)) {
            if (!line.trim().isEmpty()) result.add(line.trim());
        }
        return result;
    }

    private static final class Row implements Comparable<Row> {
        final String className, method, descriptor, file;
        final int line;
        Row(String className, String method, String descriptor, int line, String file) {
            this.className = className; this.method = method; this.descriptor = descriptor; this.line = line; this.file = file;
        }
        @Override public int compareTo(Row other) {
            int value = className.compareTo(other.className);
            if (value == 0) value = method.compareTo(other.method);
            if (value == 0) value = descriptor.compareTo(other.descriptor);
            if (value == 0) value = Integer.compare(line, other.line);
            return value;
        }
    }
}
