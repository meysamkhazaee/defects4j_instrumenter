package toy;

import static org.junit.Assert.*;
import org.junit.*;
import org.junit.runners.MethodSorters;

@FixMethodOrder(MethodSorters.NAME_ASCENDING)
public class CalcTest {
    @Test public void clean() { assertEquals(3, new Calc().abs(3)); }
    @Test public void fails() { assertEquals(2, new Calc().abs(-2)); }
    @Test public void hitsFault() { assertEquals(7, new Calc().abs(7)); }
    @Test public void noProductionCode() { assertTrue(true); }
    @Test public void text() { assertEquals("v012!.r", new Calc().text("a")); }
    @Test public void assumed() { Assume.assumeTrue(false); }
    @Test @Ignore public void ignored() { fail(); }
}
