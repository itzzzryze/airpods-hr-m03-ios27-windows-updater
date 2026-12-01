package android.os;

public final class SystemClock {
    private SystemClock() {}
    public static long elapsedRealtime() { return System.nanoTime() / 1_000_000L; }
    public static long uptimeMillis() { return elapsedRealtime(); }
    public static void sleep(long milliseconds) {
        if (milliseconds <= 0) return;
        boolean interrupted = false;
        long end = System.nanoTime() + milliseconds * 1_000_000L;
        while (true) {
            long remaining = end - System.nanoTime();
            if (remaining <= 0) break;
            try { Thread.sleep(remaining / 1_000_000L, (int) (remaining % 1_000_000L)); }
            catch (InterruptedException ignored) { interrupted = true; }
        }
        if (interrupted) Thread.currentThread().interrupt();
    }
}
