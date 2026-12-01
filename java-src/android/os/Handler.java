package android.os;

import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

/** Implements only the Runnable scheduling API used by the retained SDK. */
public final class Handler {
    private final Looper looper;
    private final ConcurrentHashMap<Runnable, Set<ScheduledFuture<?>>> tasks = new ConcurrentHashMap<>();
    public Handler() { this(Looper.getMainLooper()); }
    public Handler(Looper looper) {
        if (looper == null) throw new NullPointerException("looper");
        this.looper = looper;
    }
    public Looper getLooper() { return looper; }
    public boolean post(Runnable runnable) { return postDelayed(runnable, 0); }
    public boolean postDelayed(Runnable runnable, long delayMillis) {
        if (runnable == null) throw new NullPointerException("runnable");
        Set<ScheduledFuture<?>> set = tasks.computeIfAbsent(runnable, ignored -> ConcurrentHashMap.newKeySet());
        AtomicReference<ScheduledFuture<?>> reference = new AtomicReference<>();
        ScheduledFuture<?> future = looper.executor.schedule(() -> {
            try { runnable.run(); }
            catch (Throwable failure) {
                android.util.Log.e("DesktopHandler", "SDK callback failed", failure);
                hr.bridge.Events.emit("callback_error", failure.toString());
            } finally {
                ScheduledFuture<?> own = reference.get();
                if (own != null) set.remove(own);
                if (set.isEmpty()) tasks.remove(runnable, set);
            }
        }, Math.max(0, delayMillis), TimeUnit.MILLISECONDS);
        reference.set(future);
        set.add(future);
        if (future.isDone()) {
            set.remove(future);
            if (set.isEmpty()) tasks.remove(runnable, set);
        }
        return true;
    }
    public void removeCallbacks(Runnable runnable) {
        Set<ScheduledFuture<?>> removed = tasks.remove(runnable);
        if (removed != null) for (ScheduledFuture<?> future : removed) future.cancel(false);
    }
    public void removeCallbacksAndMessages(Object token) {
        if (token != null) throw new UnsupportedOperationException("Message tokens are not used by this SDK adapter");
        for (Runnable runnable : tasks.keySet()) removeCallbacks(runnable);
    }
}
