package toy;

import static org.junit.Assert.*;
import java.util.*;
import org.junit.*;
import org.junit.runner.RunWith;
import org.junit.runners.Parameterized;

@RunWith(Parameterized.class)
public class ParamTest {
    private final int x;
    public ParamTest(int x) { this.x = x; }
    @Parameterized.Parameters public static Collection<Object[]> data() {
        return Arrays.asList(new Object[][] {{1}, {-1}});
    }
    @Test public void abs() { assertEquals(1, new Calc().abs(x)); }
}
