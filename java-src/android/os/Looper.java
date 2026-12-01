package android.os;

import java.util.concurrent.ScheduledThreadPoolExecutor;

/** Small desktop event loop; SDK work is serialized on one daemon thread. */
public final class Looper {
    private static final Looper MAIN = new Looper();
    final ScheduledThreadPoolExecutor executor;
    private Looper() {
        executor = new ScheduledThreadPoolExecutor(1, runnable -> {
            Thread thread = new Thread(runnable, "hr-sdk-main");
            thread.setDaemon(true);
            return thread;
        });
        executor.setRemoveOnCancelPolicy(true);
    }
    public static Looper getMainLooper() { return MAIN; }
    public static Looper myLooper() { return MAIN; }
}
