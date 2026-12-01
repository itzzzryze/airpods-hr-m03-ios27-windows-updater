package android.util;

import java.io.PrintWriter;
import java.io.StringWriter;

public final class Log {
    public static final int VERBOSE=2, DEBUG=3, INFO=4, WARN=5, ERROR=6, ASSERT=7;
    private Log() {}
    public static boolean isLoggable(String tag, int level) {
        return level >= WARN || Boolean.getBoolean("hr.sdk.verbose");
    }
    public static int println(int level, String tag, String message) {
        if (!isLoggable(tag, level)) return 0;
        String text = String.valueOf(message).replace('\r', ' ').replace('\n', ' ');
        if (text.length() > 2000) text = text.substring(0, 2000) + " [truncated]";
        System.err.println("SDK " + tag + ": " + text);
        return text.length();
    }
    public static int v(String tag,String message) { return println(VERBOSE,tag,message); }
    public static int d(String tag,String message) { return println(DEBUG,tag,message); }
    public static int i(String tag,String message) { return println(INFO,tag,message); }
    public static int w(String tag,String message) { return println(WARN,tag,message); }
    public static int e(String tag,String message) { return println(ERROR,tag,message); }
    public static int v(String tag,String message,Throwable failure) { return v(tag,message+" "+failure); }
    public static int d(String tag,String message,Throwable failure) { return d(tag,message+" "+failure); }
    public static int i(String tag,String message,Throwable failure) { return i(tag,message+" "+failure); }
    public static int w(String tag,String message,Throwable failure) { return w(tag,message+" "+failure); }
    public static int e(String tag,String message,Throwable failure) { return e(tag,message+" "+failure); }
    public static String getStackTraceString(Throwable failure) {
        StringWriter text = new StringWriter();
        failure.printStackTrace(new PrintWriter(text));
        return text.toString();
    }
}
