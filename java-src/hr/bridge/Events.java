package hr.bridge;

/** Small JSON-line event stream, separate from the framed TCP byte stream. */
public final class Events {
    private static final long START = System.nanoTime();
    private static volatile java.util.function.Consumer<String> failureHandler;
    private Events() {}
    private static String quote(String text) {
        StringBuilder out=new StringBuilder("\"");
        for(char c:String.valueOf(text).toCharArray()) {
            if(c=='"'||c=='\\') out.append('\\').append(c);
            else if(c<32) out.append(String.format("\\u%04x",(int)c));
            else out.append(c);
        }
        return out.append('"').toString();
    }
    public static synchronized void emit(String event,String detail) {
        System.out.println("{\"event\":"+quote(event)+",\"detail\":"+quote(detail)+",\"elapsed_ms\":"+((System.nanoTime()-START)/1_000_000L)+"}");
        if(event.equals("callback_error") && failureHandler!=null) failureHandler.accept(detail);
    }
    public static void onCallbackFailure(java.util.function.Consumer<String> handler) { failureHandler=handler; }
}
