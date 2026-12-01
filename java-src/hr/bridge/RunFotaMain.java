package hr.bridge;

import android.content.Context;
import android.os.Handler;
import com.airoha.libbase.constant.AgentPartnerEnum;
import com.airoha.libfota1562.Airoha1562FotaListener;
import com.airoha.libfota1562.AirohaFotaExListener1562;
import com.airoha.libfota1562.AirohaFotaMgrEx1562;
import com.airoha.libfota1562.constant.FotaDualActionEnum;
import com.airoha.libfota1562.constant.FotaDualInfo;
import com.airoha.libfota1562.constant.FotaSingleActionEnum;
import com.airoha.libfota1562.constant.FotaSingleInfo;
import com.airoha.liblinker.AirohaLinker;
import com.airoha.liblinker.host.GeneralHost;
import com.airoha.liblinker.host.HostStateListener;
import com.airoha.liblinker.model.SppLinkParam;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;

/**
 * Explicit write-mode entry point around the original, unmodified FOTA engine.
 * Profile and package authorization belong to the launcher before this runs.
 * Success here means SDK reboot/state confirmation, not independent firmware
 * identity confirmation. The launcher must check the post-update identity.
 */
public final class RunFotaMain {
    private static final int BATTERY_THRESHOLD=50;
    private static Path image(String value) throws Exception {
        Path path=Path.of(value).toAbsolutePath().normalize();
        if(!Files.isRegularFile(path) || !Files.isReadable(path)) throw new IllegalArgumentException("Firmware file unavailable");
        long length=Files.size(path);
        if(length<1 || length>16*1024*1024) throw new IllegalArgumentException("Firmware file size outside adapter limits");
        return path;
    }
    private static Map<String,String> arguments(String[] argv) {
        Map<String,String> result=new HashMap<>();
        for(int i=0;i<argv.length;i++) {
            String key=argv[i];
            if(key.equals("--execute-fota")) {
                if(result.put(key,"true")!=null) throw new IllegalArgumentException("Duplicate option "+key);
            } else {
                if(!java.util.Set.of("--address","--port","--token","--left","--right","--timeout-seconds").contains(key)
                        || ++i>=argv.length || result.put(key,argv[i])!=null) throw new IllegalArgumentException("Invalid option "+key);
            }
        }
        for(String key:java.util.Set.of("--execute-fota","--address","--port","--token","--left","--right"))
            if(!result.containsKey(key)) throw new IllegalArgumentException("Missing option "+key);
        return result;
    }
    public static void main(String[] args) {
        int exitCode;
        try { exitCode=run(arguments(args)); }
        catch(Throwable failure) {
            Events.emit("FAILED","adapter_exception: "+failure);
            failure.printStackTrace(System.err);
            exitCode=2;
        }
        System.exit(exitCode);
    }
    private static int run(Map<String,String> options) throws Exception {
        String address=options.get("--address");
        if(!address.matches("(?i)([0-9a-f]{2}:){5}[0-9a-f]{2}")) throw new IllegalArgumentException("Invalid Bluetooth address");
        int port=Integer.parseInt(options.get("--port"));
        if(port<1 || port>65535) throw new IllegalArgumentException("Invalid loopback port");
        String token=options.get("--token");
        if(!token.matches("[0-9a-fA-F]{32}")) throw new IllegalArgumentException("Invalid session token");
        int timeout=Integer.parseInt(options.getOrDefault("--timeout-seconds","1800"));
        if(timeout<30 || timeout>3600) throw new IllegalArgumentException("Invalid operation timeout");
        Path left=image(options.get("--left")),right=image(options.get("--right"));
        System.setProperty("hr.bridge.port",Integer.toString(port));
        System.setProperty("hr.bridge.token",token);
        System.setProperty("hr.bridge.allowNetwork","true");
        Context context=new Context();
        Handler main=new Handler(context.getMainLooper());
        SppLinkParam parameter=new SppLinkParam(address);
        GeneralHost host=new GeneralHost(context,parameter);
        AirohaLinker linker=new AirohaLinker(context);
        linker.attachHost(host);
        AirohaFotaMgrEx1562 engine=new AirohaFotaMgrEx1562(address,linker,parameter);
        CountDownLatch finished=new CountDownLatch(1);
        AtomicReference<String> failure=new AtomicReference<>();
        AtomicBoolean transferComplete=new AtomicBoolean();
        AtomicBoolean commitStarted=new AtomicBoolean();
        AtomicBoolean commitComplete=new AtomicBoolean();
        AtomicBoolean rebooted=new AtomicBoolean();
        AtomicBoolean bothTransferStates=new AtomicBoolean();
        AtomicBoolean bothRebootStates=new AtomicBoolean();
        AtomicBoolean cancelRequested=new AtomicBoolean();
        AtomicBoolean engineEntered=new AtomicBoolean();
        java.util.function.Consumer<String> fail=reason -> {
            if(failure.compareAndSet(null,reason)) Events.emit("FAILED",reason);
            finished.countDown();
        };
        Events.onCallbackFailure(reason -> fail.accept("SDK callback exception: "+reason));
        Thread.setDefaultUncaughtExceptionHandler((thread,error) -> fail.accept("Uncaught exception in "+thread.getName()+": "+error));
        engine.addAirohaFotaListener("desktop-run",new AirohaFotaExListener1562() {
            private final int[] previousProgress={-1,-1};
            public void onAgentChannelReceived(boolean isRight) { Events.emit("AGENT_CHANNEL",isRight?"right":"left"); }
            public void onProgressChanged(int role,int progress) {
                if(role<0 || role>=previousProgress.length) { Events.emit("PROGRESS","role="+role+" percent="+progress); return; }
                if(previousProgress[role]!=progress) {
                    previousProgress[role]=progress;
                    Events.emit("PROGRESS","role="+role+" percent="+progress);
                }
            }
            public void onFailed(int stage,int error) {
                String message;
                try { message=engine.findErrorMsg(error); } catch(RuntimeException unknown) { message="Unknown SDK error"; }
                if(cancelRequested.get() && error==9) Events.emit("CANCELLED","Original SDK completed its user-cancellation sequence");
                fail.accept("stage="+stage+" error="+error+" "+message);
            }
            public void onTransferCompleted() {
                if(failure.get()!=null || cancelRequested.get() || !transferComplete.compareAndSet(false,true)) return;
                if(!bothTransferStates.get()) {
                    fail.accept("Transfer callback without both observed FOTA states 0x0311");
                    return;
                }
                Events.emit("TRANSFER_COMPLETE","Both-side transfer/state callback received; beginning SDK integrity and commit sequence");
                main.post(() -> {
                    if(failure.get()!=null || cancelRequested.get()) return;
                    commitStarted.set(true);
                    Events.emit("COMMIT_STARTED","battery_threshold="+BATTERY_THRESHOLD);
                    engine.startCommitProcess(BATTERY_THRESHOLD);
                });
            }
            public void onCompleted() {
                commitComplete.set(true);
                Events.emit("COMMIT_COMPLETE","SDK disconnect callback only; awaiting reconnect and state verification");
            }
            public void onDeviceRebooted() {
                if(!transferComplete.get() || !commitStarted.get() || !commitComplete.get() || !bothRebootStates.get()) {
                    fail.accept("Unexpected reboot callback without completed transfer/commit lifecycle");
                    return;
                }
                rebooted.set(true);
                Events.emit("DEVICE_REBOOTED","Original SDK completed reconnect/state checks; independent firmware identity check still required");
                finished.countDown();
            }
        });
        engine.addListener("desktop-observe",new Airoha1562FotaListener() {
            public void notifyCompleted(String message) { Events.emit("SDK_STAGE_SEQUENCE_COMPLETE",message); }
            public void notifyError(int stage,int error,String message) { fail.accept("stage="+stage+" error="+error+" "+message); }
            public void notifyInterrupted(String message) { fail.accept("interrupted: "+message); }
            public void notifyStatus(String status) { Events.emit("SDK_STATUS",status); }
            public void onAvailableDualActionUpdated(FotaDualActionEnum action) { Events.emit("SDK_DUAL_ACTION",action.toString()); }
            public void onAvailableSingleActionUpdated(FotaSingleActionEnum action) { Events.emit("SDK_SINGLE_ACTION",action.toString()); }
            public void onBatteryStatusReceived(byte role,int status) { Events.emit("BATTERY","role="+(role&255)+" percent="+status); }
            public void onDualFotaInfoUpdated(FotaDualInfo info) {
                String agent=String.valueOf(info.agentFotaState).replace(" ","").trim();
                String partner=String.valueOf(info.partnerFotaState).replace(" ","").trim();
                bothTransferStates.set(agent.equalsIgnoreCase("0311") && partner.equalsIgnoreCase("0311"));
                if(commitComplete.get()) bothRebootStates.set(agent.equalsIgnoreCase("0101") && partner.equalsIgnoreCase("0101"));
                Events.emit("DUAL_INFO","agent_state="+agent+" partner_state="+partner+" agent_version="+info.agentVersion+" partner_version="+info.partnerVersion);
            }
            public void onSingleFotaInfoUpdated(FotaSingleInfo info) { Events.emit("SINGLE_INFO","Unexpected single-mode information callback"); }
            public void onFileSystemTypeReceived(boolean needsUpgrade) {
                Events.emit("FILESYSTEM_UPGRADE_REQUIRED",Boolean.toString(needsUpgrade));
                if(needsUpgrade) fail.accept("SDK requires a separate filesystem image; this FOTA-only launcher does not provide one");
            }
            public void onFileSystemVersionReceived(AgentPartnerEnum role,String version) { Events.emit("FILESYSTEM_VERSION",role+" "+version); }
            public void onProgressUpdated(String stage,int completedStages,int totalStages,int completedTasks,int totalTasks) {}
        });
        AtomicBoolean engineStarted=new AtomicBoolean();
        host.addHostStateListener("desktop-start",new HostStateListener() {
            public void onHostConnected() {}
            public void onHostWaitingConnectable() {}
            public void onHostDisconnected() {}
            public void onHostError(int error) { fail.accept("Transport connection failed: "+error); }
            public void onHostInitialized() {
                if(engineStarted.compareAndSet(false,true)) main.post(() -> {
                    if(failure.get()==null && !cancelRequested.get()) {
                        engineEntered.set(true);
                        engine.start(parameter,BATTERY_THRESHOLD,true,true,true);
                    }
                });
            }
        });
        Thread controls=new Thread(() -> {
            try {
                BufferedReader input=new BufferedReader(new InputStreamReader(System.in,StandardCharsets.US_ASCII));
                String line;
                while((line=input.readLine())!=null) {
                    if(!line.equals("CANCEL")) { Events.emit("CONTROL_REJECTED","Expected CANCEL"); continue; }
                    if(finished.getCount()==0 || !cancelRequested.compareAndSet(false,true)) continue;
                    Events.emit("CANCEL_REQUESTED","Calling the original SDK cancellation flow; waiting up to 30 seconds for its result");
                    main.post(() -> {
                        if(finished.getCount()==0) return;
                        if(!engineEntered.get()) {
                            Events.emit("CANCELLED","Cancelled before the firmware engine started");
                            fail.accept("Cancelled before starting FOTA");
                            return;
                        }
                        main.postDelayed(() -> {
                            if(finished.getCount()!=0) fail.accept("SDK cancellation deadline expired; cancellation was not confirmed");
                        },30000);
                        engine.cancel();
                    });
                }
            } catch(java.io.IOException failureReadingControl) {
                Events.emit("CONTROL_CLOSED",failureReadingControl.toString());
            }
        },"hr-controls");
        controls.setDaemon(true);
        try {
            engine.setFilePath(right.toString(),left.toString(),null);
            Events.emit("SDK_START","tws=true background=true resumable=true battery_threshold="+BATTERY_THRESHOLD+"; includes NV preparation writes");
            controls.start();
            // The Android app also starts the engine on an established host.
            // This avoids duplicate registration of the engine's same listener
            // under its base and extended manager names.
            if(!host.openBus()) fail.accept("Could not begin the transport lifecycle");
            if(!finished.await(timeout,TimeUnit.SECONDS)) fail.accept("Operation deadline expired; completion has not been confirmed");
            if(failure.get()!=null || !rebooted.get()) return 1;
            Events.emit("POST_UPDATE_VERIFICATION_REQUIRED","Read the device firmware identity after this JVM exits");
            return 0;
        } finally {
            main.removeCallbacksAndMessages(null);
            engine.removeAirohaFotaListener("desktop-run");
            engine.removeListener("desktop-observe");
            engine.destroy();
            linker.releaseAllResource();
            Events.onCallbackFailure(null);
            Events.emit("TRANSPORT_COUNTS","tx="+host.getTxFrameCount()+" rx="+host.getRxFrameCount());
        }
    }
}
