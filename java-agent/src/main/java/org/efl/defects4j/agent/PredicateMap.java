package org.efl.defects4j.agent;

import java.io.BufferedReader;
import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/** class -> (method, descriptor, line) -> point id. Every class also gets a dense index. */
final class PredicateMap {
    private final Map<String, Map<String, Integer>> values = new HashMap<String, Map<String, Integer>>();
    private final Map<String, Integer> classIndex = new HashMap<String, Integer>();
    private final List<Integer> owners = new ArrayList<Integer>();

    private PredicateMap() {}

    static PredicateMap load(File file) throws IOException {
        PredicateMap result = new PredicateMap();
        result.owners.add(-1);
        try (BufferedReader reader = Files.newBufferedReader(file.toPath(), StandardCharsets.UTF_8)) {
            String line;
            while ((line = reader.readLine()) != null) {
                if (line.isEmpty() || line.charAt(0) == '#') continue;
                String[] parts = line.split("\t", 5);
                if (parts.length != 5) throw new IOException("Malformed mapping row: " + line);
                int id = Integer.parseInt(parts[0]);
                if (id != result.owners.size()) throw new IOException("Point ids must be 1..N in order: " + line);
                Map<String, Integer> points = result.values.get(parts[1]);
                if (points == null) {
                    points = new HashMap<String, Integer>();
                    result.values.put(parts[1], points);
                    result.classIndex.put(parts[1], result.classIndex.size());
                }
                points.put(parts[2] + parts[3] + "#" + parts[4], id);
                result.owners.add(result.classIndex.get(parts[1]));
            }
        }
        return result;
    }

    Integer find(String className, String methodName, String descriptor, int line) {
        Map<String, Integer> points = values.get(className);
        return points == null ? null : points.get(methodName + descriptor + "#" + line);
    }

    boolean containsClass(String internalName) { return values.containsKey(internalName); }
    int indexOf(String internalName) { return classIndex.get(internalName); }
    int classCount() { return classIndex.size(); }

    int[] classOfId() {
        int[] result = new int[owners.size()];
        for (int i = 0; i < result.length; i++) result[i] = owners.get(i);
        return result;
    }
}
