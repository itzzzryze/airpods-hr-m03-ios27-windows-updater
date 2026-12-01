package android.content;

import android.os.Looper;

/** Deliberately exposes no Android Bluetooth or other system services. */
public class Context {
    public Looper getMainLooper() { return Looper.getMainLooper(); }
    public Context getApplicationContext() { return this; }
    public Object getSystemService(String service) {
        throw new UnsupportedOperationException("Desktop adapter has no Android system service: " + service);
    }
}
