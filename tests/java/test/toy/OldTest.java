package toy;

public class OldTest extends junit.framework.TestCase {
    public void testA() { assertEquals(1, new Calc().abs(1)); }
    public void testB() { assertEquals("v012!.r", new Calc().text("b")); }
    public void testHang() throws Exception { if (true) Thread.sleep(600000); }
    public void testExit() { System.exit(0); }
    public void testZ() { assertEquals(4, new Calc().abs(4)); }
}
