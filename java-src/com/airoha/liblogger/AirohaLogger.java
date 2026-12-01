package com.airoha.liblogger;

import android.util.Log;

/** Logging adapter only; the FOTA protocol classes remain in the SDK JAR. */
public final class AirohaLogger {
    private static final AirohaLogger INSTANCE = new AirohaLogger();
    private int level = Boolean.getBoolean("hr.sdk.verbose") ? 1 : 5;
    private AirohaLogger() {}
    public static AirohaLogger getInstance() { return INSTANCE; }
    public void setLogLevel(int level) { this.level=level; }
    public void clearLog() {}
    private void output(int at, String tag, String text) {
        if (at >= level) Log.println(at + 1, tag, text);
    }
    private String describe(byte[] bytes) { return "byte array (" + (bytes==null?0:bytes.length) + " bytes)"; }
    public void v(String tag,String text) { output(1,tag,text); }
    public void d(String tag,String text) { output(2,tag,text); }
    public void i(String tag,String text) { output(3,tag,text); }
    public void w(String tag,String text) { output(4,tag,text); }
    public void e(String tag,String text) { output(5,tag,text); }
    public void v(String tag,byte[] bytes) { v(tag,describe(bytes)); }
    public void d(String tag,byte[] bytes) { d(tag,describe(bytes)); }
    public void i(String tag,byte[] bytes) { i(tag,describe(bytes)); }
    public void w(String tag,byte[] bytes) { w(tag,describe(bytes)); }
    public void e(String tag,byte[] bytes) { e(tag,describe(bytes)); }
    public void e(Exception failure) { e("Airoha-Exception",failure.toString()); }
    public void raw(String file,String tag,String text) { d(tag,text); }
    public void raw(String file,String tag,byte[] bytes) { d(tag,describe(bytes)); }
}
