package org.efl.defects4j.agent;

import java.io.File;
import java.lang.instrument.Instrumentation;
import java.util.jar.JarFile;

public final class Agent {
    private Agent() {}

    /** Any initialisation problem aborts the JVM: an untraced run must never look like an empty trace. */
    public static void premain(String agentArgs, Instrumentation instrumentation) {
        try {
            File agentFile = new File(Agent.class.getProtectionDomain().getCodeSource().getLocation().toURI());
            File runtimeFile = new File(agentFile.getParentFile(), "defects4j-efl-runtime.jar");
            if (!runtimeFile.isFile()) throw new IllegalStateException("missing " + runtimeFile);
            instrumentation.appendToBootstrapClassLoaderSearch(new JarFile(runtimeFile));
            AgentConfig config = AgentConfig.load(agentArgs);
            PredicateMap mapping = PredicateMap.load(config.mappingFile);
            TraceRuntime.configure(config.outputDirectory, mapping.classOfId(), mapping.classCount(),
                    config.eventCap, config.byteLimit);
            instrumentation.addTransformer(new EflTransformer(mapping), false);
        } catch (Throwable error) {
            System.err.println("[EFL-AGENT] initialization failed: " + error);
            error.printStackTrace(System.err);
            Runtime.getRuntime().halt(97);
        }
    }
}
