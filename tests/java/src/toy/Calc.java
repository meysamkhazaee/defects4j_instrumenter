package toy;

public class Calc {
    static final int[] TABLE = build();
    int base = 1;

    static int[] build() {
        return new int[] {1, 2, 3};
    }

    int abs(int x) {
        if (x < 0 ||
                x == 7) {
            return x; // fault: should be -x
        }
        return x;
    }

    String text(Object value) {
        StringBuilder out = new StringBuilder(
                value == null
                        ? "null"
                        : new StringBuilder("v").toString());
        for (int i = 0; i < 3; i++) out.append(i);
        try {
            out.append(TABLE[5]);
        } catch (ArrayIndexOutOfBoundsException e) {
            out.append('!');
        } finally {
            out.append('.');
        }
        Runnable r = new Runnable() {
            public void run() {
                out.append('r');
            }
        };
        r.run();
        return out.toString();
    }
}
