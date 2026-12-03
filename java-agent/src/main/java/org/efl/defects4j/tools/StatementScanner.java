package org.efl.defects4j.tools;

import com.sun.source.tree.*;
import com.sun.source.util.JavacTask;
import com.sun.source.util.SourcePositions;
import com.sun.source.util.TreePathScanner;
import com.sun.source.util.Trees;
import java.io.File;
import java.io.PrintStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.Arrays;
import java.util.List;
import javax.tools.JavaCompiler;
import javax.tools.StandardJavaFileManager;
import javax.tools.ToolProvider;

/**
 * Parses Java sources (no attribution) and prints line ranges: file, kind, first line, last line, last line of body.
 * Kinds: stmt, local, field (with initialiser), bare (declaration without code), header, method, init, class.
 */
public final class StatementScanner {
    private StatementScanner() {}

    public static void main(String[] args) throws Exception {
        List<String> files = Files.readAllLines(new File(args[0]).toPath(), StandardCharsets.UTF_8);
        try (PrintStream out = new PrintStream(args[1], "UTF-8")) {
            JavaCompiler compiler = ToolProvider.getSystemJavaCompiler();
            for (String file : files) {
                StandardJavaFileManager manager = compiler.getStandardFileManager(null, null, StandardCharsets.ISO_8859_1);
                JavacTask task = (JavacTask) compiler.getTask(null, manager, diagnostic -> { },
                        Arrays.asList("-proc:none"), null, manager.getJavaFileObjects(file));
                SourcePositions positions = Trees.instance(task).getSourcePositions();
                for (CompilationUnitTree unit : task.parse()) new Scan(file, unit, positions, out).scan(unit, null);
            }
        }
    }

    private static final class Scan extends TreePathScanner<Void, Void> {
        private final String file;
        private final CompilationUnitTree unit;
        private final SourcePositions positions;
        private final PrintStream out;

        Scan(String file, CompilationUnitTree unit, SourcePositions positions, PrintStream out) {
            this.file = file; this.unit = unit; this.positions = positions; this.out = out;
        }

        private int first(Tree t) { return line(positions.getStartPosition(unit, t)); }
        private int last(Tree t) { return line(positions.getEndPosition(unit, t) - 1); }
        private int line(long position) { return position < 0 ? -1 : (int) unit.getLineMap().getLineNumber(position); }

        private void row(String kind, int from, int to, int bodyEnd) {
            if (from > 0 && to >= from) out.println(file + "\t" + kind + "\t" + from + "\t" + to + "\t" + bodyEnd);
        }
        private void row(String kind, Tree t) { row(kind, first(t), last(t), last(t)); }
        private void header(Tree from, Tree to) { if (to != null) row("header", first(from), last(to), last(to)); }

        @Override public Void visitExpressionStatement(ExpressionStatementTree t, Void v) {
            Tree parent = getCurrentPath().getParentPath().getLeaf();
            if (!(parent instanceof ForLoopTree)) row("stmt", t);
            return super.visitExpressionStatement(t, v);
        }
        @Override public Void visitReturn(ReturnTree t, Void v) { row("stmt", t); return super.visitReturn(t, v); }
        @Override public Void visitThrow(ThrowTree t, Void v) { row("stmt", t); return super.visitThrow(t, v); }
        @Override public Void visitBreak(BreakTree t, Void v) { row("stmt", t); return super.visitBreak(t, v); }
        @Override public Void visitContinue(ContinueTree t, Void v) { row("stmt", t); return super.visitContinue(t, v); }
        @Override public Void visitAssert(AssertTree t, Void v) { row("stmt", t); return super.visitAssert(t, v); }

        @Override public Void visitVariable(VariableTree t, Void v) {
            Tree parent = getCurrentPath().getParentPath().getLeaf();
            if (parent instanceof ClassTree) row(t.getInitializer() == null ? "bare" : "field", t);
            else if (parent instanceof BlockTree || parent instanceof CaseTree)
                row(t.getInitializer() == null ? "bare" : "local", t);
            return super.visitVariable(t, v);
        }
        @Override public Void visitIf(IfTree t, Void v) { header(t, t.getCondition()); return super.visitIf(t, v); }
        @Override public Void visitWhileLoop(WhileLoopTree t, Void v) { header(t, t.getCondition()); return super.visitWhileLoop(t, v); }
        @Override public Void visitDoWhileLoop(DoWhileLoopTree t, Void v) { header(t.getCondition(), t.getCondition()); return super.visitDoWhileLoop(t, v); }
        @Override public Void visitSwitch(SwitchTree t, Void v) { header(t, t.getExpression()); return super.visitSwitch(t, v); }
        @Override public Void visitSynchronized(SynchronizedTree t, Void v) { header(t, t.getExpression()); return super.visitSynchronized(t, v); }
        @Override public Void visitEnhancedForLoop(EnhancedForLoopTree t, Void v) { header(t, t.getExpression()); return super.visitEnhancedForLoop(t, v); }
        @Override public Void visitForLoop(ForLoopTree t, Void v) {
            int to = first(t);
            for (Tree part : t.getInitializer()) to = Math.max(to, last(part));
            if (t.getCondition() != null) to = Math.max(to, last(t.getCondition()));
            for (Tree part : t.getUpdate()) to = Math.max(to, last(part));
            row("header", first(t), to, to);
            return super.visitForLoop(t, v);
        }
        @Override public Void visitCatch(CatchTree t, Void v) { header(t, t.getParameter()); return super.visitCatch(t, v); }
        @Override public Void visitTry(TryTree t, Void v) {
            for (Tree resource : t.getResources()) row("local", resource);
            return super.visitTry(t, v);
        }
        @Override public Void visitMethod(MethodTree t, Void v) {
            if (first(t) > 0) {
                int to = t.getBody() == null ? last(t) : first(t.getBody());
                row("method", first(t), to, last(t));
            }
            return super.visitMethod(t, v);
        }
        @Override public Void visitBlock(BlockTree t, Void v) {
            if (getCurrentPath().getParentPath().getLeaf() instanceof ClassTree) row("init", first(t), first(t), last(t));
            return super.visitBlock(t, v);
        }
        @Override public Void visitLambdaExpression(LambdaExpressionTree t, Void v) {
            if (t.getBody() instanceof BlockTree) row("lambda", first(t), first(t), last(t));
            return super.visitLambdaExpression(t, v);
        }
        @Override public Void visitClass(ClassTree t, Void v) {
            if (first(t) > 0 && !(getCurrentPath().getParentPath().getLeaf() instanceof NewClassTree)) {
                int to = first(t);
                for (Tree part : t.getImplementsClause()) to = Math.max(to, last(part));
                if (t.getExtendsClause() != null) to = Math.max(to, last(t.getExtendsClause()));
                row("class", first(t), to, last(t));
            }
            return super.visitClass(t, v);
        }
    }
}
