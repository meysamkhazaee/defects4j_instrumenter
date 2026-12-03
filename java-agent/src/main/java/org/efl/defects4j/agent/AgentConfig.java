package org.efl.defects4j.agent;

import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.util.Properties;

final class AgentConfig {
    final File mappingFile;
    final File outputDirectory;
    final long eventCap;
    final long byteLimit;

    private AgentConfig(Properties p) throws IOException {
        mappingFile = new File(required(p, "mapping"));
        outputDirectory = new File(required(p, "output_dir"));
        eventCap = Long.parseLong(p.getProperty("event_cap", "0").trim());
        byteLimit = Long.parseLong(p.getProperty("byte_limit", "0").trim());
    }

    static AgentConfig load(String path) throws IOException {
        if (path == null || path.trim().isEmpty()) {
            throw new IOException("The EFL Java agent requires a properties-file path as its argument");
        }
        Properties properties = new Properties();
        try (FileInputStream input = new FileInputStream(path)) {
            properties.load(input);
        }
        return new AgentConfig(properties);
    }

    private static String required(Properties properties, String key) throws IOException {
        String value = properties.getProperty(key);
        if (value == null || value.trim().isEmpty()) {
            throw new IOException("Missing Java agent property: " + key);
        }
        return value.trim();
    }
}
