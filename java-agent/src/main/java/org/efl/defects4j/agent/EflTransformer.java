package org.efl.defects4j.agent;

import java.lang.instrument.ClassFileTransformer;
import java.security.ProtectionDomain;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.objectweb.asm.ClassReader;
import org.objectweb.asm.ClassVisitor;
import org.objectweb.asm.ClassWriter;
import org.objectweb.asm.Handle;
import org.objectweb.asm.Label;
import org.objectweb.asm.MethodVisitor;
import org.objectweb.asm.Opcodes;

/**
 * Inserts TraceRuntime.hit(id) at every mapped line entry. Frames are kept, never recomputed: no class of the
 * program is loaded by the transformer, so the program's own class loading order is unchanged.
 */
final class EflTransformer implements ClassFileTransformer {
    private static final String RUNTIME = "org/efl/defects4j/agent/TraceRuntime";
    private final PredicateMap mapping;

    EflTransformer(PredicateMap mapping) { this.mapping = mapping; }

    @Override
    public byte[] transform(ClassLoader loader, String className, Class<?> redefined,
                            ProtectionDomain domain, byte[] bytes) {
        if (className == null || className.startsWith("org/efl/defects4j/") || !mapping.containsClass(className)) {
            return null;
        }
        try {
            return instrument(bytes, className, mapping);
        } catch (Throwable error) {
            TraceRuntime.agentError("failed to instrument " + className + ": " + error);
            return null;
        }
    }

    static byte[] instrument(byte[] bytes, String className, PredicateMap mapping) {
        ClassReader reader = new ClassReader(bytes);
        ClassWriter writer = new ClassWriter(reader, ClassWriter.COMPUTE_MAXS);
        reader.accept(new TraceClassVisitor(writer, className, mapping), 0);
        return writer.toByteArray();
    }

    private static final class TraceClassVisitor extends ClassVisitor {
        private final String className;
        private final PredicateMap mapping;
        private int version;

        TraceClassVisitor(ClassVisitor delegate, String className, PredicateMap mapping) {
            super(Opcodes.ASM6, delegate);
            this.className = className;
            this.mapping = mapping;
        }

        @Override
        public void visit(int version, int access, String name, String sig, String superName, String[] interfaces) {
            this.version = version & 0xffff;
            super.visit(version, access, name, sig, superName, interfaces);
        }

        @Override
        public MethodVisitor visitMethod(int access, String name, String descriptor, String sig, String[] exceptions) {
            MethodVisitor delegate = super.visitMethod(access, name, descriptor, sig, exceptions);
            if ((access & (Opcodes.ACC_ABSTRACT | Opcodes.ACC_NATIVE)) != 0) return delegate;
            int initialiser = "<clinit>".equals(name) ? mapping.indexOf(className) : -1;
            return new TraceMethodVisitor(delegate, className, name, descriptor, mapping, initialiser, version);
        }
    }

    private static final class TraceMethodVisitor extends MethodVisitor {
        private final String className, methodName, descriptor;
        private final PredicateMap mapping;
        private final int initialiser;
        private final int version;
        private int lastInjectedLine = Integer.MIN_VALUE;
        private int pending;
        private final List<Label> openLabels = new ArrayList<Label>();
        private final Map<Label, Label> newLabels = new HashMap<Label, Label>();
        private final Label start = new Label();

        TraceMethodVisitor(MethodVisitor delegate, String className, String methodName, String descriptor,
                           PredicateMap mapping, int initialiser, int version) {
            super(Opcodes.ASM6, delegate);
            this.className = className;
            this.methodName = methodName;
            this.descriptor = descriptor;
            this.mapping = mapping;
            this.initialiser = initialiser;
            this.version = version;
        }

        @Override public void visitCode() {
            super.visitCode();
            if (initialiser >= 0) {
                super.visitLdcInsn(Integer.valueOf(initialiser));
                super.visitMethodInsn(Opcodes.INVOKESTATIC, RUNTIME, "clinitEnter", "(I)V", false);
                super.visitLabel(start);
                super.visitInsn(Opcodes.NOP);
            }
        }

        @Override public void visitLineNumber(int line, Label label) {
            super.visitLineNumber(line, label);
            if (line == lastInjectedLine) return;
            Integer id = mapping.find(className, methodName, descriptor, line);
            if (id != null) {
                pending = id;
                lastInjectedLine = line;
            }
        }

        /** The probe goes after the stack map frame of its label and before the first real instruction. */
        private void flush() {
            if (pending != 0) {
                int id = pending;
                pending = 0;
                super.visitLdcInsn(Integer.valueOf(id));
                super.visitMethodInsn(Opcodes.INVOKESTATIC, RUNTIME, "hit", "(I)V", false);
            }
            openLabels.clear();
        }

        @Override public void visitLabel(Label label) { super.visitLabel(label); openLabels.add(label); }

        @Override public void visitTypeInsn(int op, String type) {
            if (op == Opcodes.NEW && pending != 0) {
                // Frames name an uninitialised object by the label of its NEW; a probe in between needs a new label.
                List<Label> before = new ArrayList<Label>(openLabels);
                flush();
                Label moved = new Label();
                for (Label label : before) newLabels.put(label, moved);
                super.visitLabel(moved);
            } else {
                flush();
            }
            super.visitTypeInsn(op, type);
        }

        @Override public void visitFrame(int type, int nl, Object[] local, int ns, Object[] stack) {
            super.visitFrame(type, nl, remap(local), ns, remap(stack));
        }

        private Object[] remap(Object[] values) {
            if (values == null || newLabels.isEmpty()) return values;
            Object[] copy = values.clone();
            for (int i = 0; i < copy.length; i++) {
                Label moved = copy[i] instanceof Label ? newLabels.get(copy[i]) : null;
                if (moved != null) copy[i] = moved;
            }
            return copy;
        }

        @Override public void visitInsn(int op) {
            flush();
            if (op == Opcodes.RETURN && initialiser >= 0) exit();
            super.visitInsn(op);
        }

        private void exit() {
            super.visitLdcInsn(Integer.valueOf(initialiser));
            super.visitMethodInsn(Opcodes.INVOKESTATIC, RUNTIME, "clinitExit", "(I)V", false);
        }

        @Override public void visitMaxs(int maxStack, int maxLocals) {
            if (initialiser >= 0) {
                Label handler = new Label();
                super.visitTryCatchBlock(start, handler, handler, null);
                super.visitLabel(handler);
                if (version >= Opcodes.V1_6) {
                    super.visitFrame(Opcodes.F_FULL, 0, new Object[0], 1, new Object[] {"java/lang/Throwable"});
                }
                exit();
                super.visitInsn(Opcodes.ATHROW);
            }
            super.visitMaxs(maxStack, maxLocals);
        }

        @Override public void visitIntInsn(int op, int v) { flush(); super.visitIntInsn(op, v); }
        @Override public void visitVarInsn(int op, int v) { flush(); super.visitVarInsn(op, v); }
        @Override public void visitFieldInsn(int op, String o, String n, String d) { flush(); super.visitFieldInsn(op, o, n, d); }
        @Override public void visitMethodInsn(int op, String o, String n, String d, boolean i) { flush(); super.visitMethodInsn(op, o, n, d, i); }
        @Override public void visitInvokeDynamicInsn(String n, String d, Handle h, Object... a) { flush(); super.visitInvokeDynamicInsn(n, d, h, a); }
        @Override public void visitJumpInsn(int op, Label l) { flush(); super.visitJumpInsn(op, l); }
        @Override public void visitLdcInsn(Object v) { flush(); super.visitLdcInsn(v); }
        @Override public void visitIincInsn(int v, int i) { flush(); super.visitIincInsn(v, i); }
        @Override public void visitTableSwitchInsn(int a, int b, Label d, Label... l) { flush(); super.visitTableSwitchInsn(a, b, d, l); }
        @Override public void visitLookupSwitchInsn(Label d, int[] k, Label[] l) { flush(); super.visitLookupSwitchInsn(d, k, l); }
        @Override public void visitMultiANewArrayInsn(String d, int n) { flush(); super.visitMultiANewArrayInsn(d, n); }
    }
}
