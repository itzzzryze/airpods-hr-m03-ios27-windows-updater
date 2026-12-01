package hr.bridge;

import android.content.Context;
import com.airoha.libfota1562.AirohaFotaMgrEx1562;
import com.airoha.liblinker.AirohaLinker;
import com.airoha.liblinker.host.GeneralHost;
import com.airoha.liblinker.host.HostStateListener;
import com.airoha.liblinker.model.SppLinkParam;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/** Constructs the original engine; never starts FOTA or queryDualFotaInfo. */
public final class SmokeMain {
    public static void main(String[] args) throws Exception {
        boolean lifecycle=args.length==3 && args[0].equals("--lifecycle");
        if(args.length!=0 && !lifecycle) throw new IllegalArgumentException("Usage: SmokeMain [--lifecycle LOOPBACK_PORT TOKEN32HEX]");
        if(lifecycle) {
            int port=Integer.parseInt(args[1]);
            if(port<1 || port>65535) throw new IllegalArgumentException("Invalid port");
            System.setProperty("hr.bridge.port",Integer.toString(port));
            if(!args[2].matches("[0-9a-fA-F]{32}")) throw new IllegalArgumentException("Invalid session token");
            System.setProperty("hr.bridge.token",args[2]);
            System.setProperty("hr.bridge.allowNetwork","true");
        }
        String address="02:00:00:00:00:01";
        Context context=new Context();
        SppLinkParam parameter=new SppLinkParam(address);
        GeneralHost host=new GeneralHost(context,parameter);
        AirohaLinker linker=new AirohaLinker(context);
        linker.attachHost(host);
        AirohaFotaMgrEx1562 engine=new AirohaFotaMgrEx1562(address,linker,parameter);
        Events.emit("sdk_constructed",engine.getClass().getName());
        try {
            if(lifecycle) {
                CountDownLatch ready=new CountDownLatch(1);
                host.addHostStateListener("construct-smoke",new HostStateListener() {
                    public void onHostConnected() {}
                    public void onHostDisconnected() {}
                    public void onHostWaitingConnectable() {}
                    public void onHostError(int error) { Events.emit("smoke_host_error",Integer.toString(error)); }
                    public void onHostInitialized() { ready.countDown(); }
                });
                if(!host.openBus() || !ready.await(25,TimeUnit.SECONDS)) throw new IllegalStateException("Transport lifecycle did not initialize");
            }
            if(host.getTxFrameCount()!=0) throw new IllegalStateException("Construct-only smoke unexpectedly transmitted a frame");
            Events.emit("construct_only_success","tx_frames=0; no firmware or preparation methods called");
        } finally {
            engine.destroy();
            linker.releaseAllResource();
        }
    }
}
