package com.airoha.liblinker.host;

import android.content.Context;
import android.os.Handler;
import android.os.SystemClock;
import com.airoha.liblinker.model.LinkParam;
import hr.bridge.Events;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.EOFException;
import java.io.IOException;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

/**
 * Transport adapter around the unchanged SDK AbstractHost and TxScheduler.
 * Connects to loopback only. The server must signal real underlying transport
 * readiness with a zero-length prefix. Afterwards every length-prefixed item is
 * one complete, unmodified RACE frame. EOF is an actual disconnect, not success.
 */
public final class GeneralHost extends AbstractHost {
    private static final int MAX_FRAME = 2000;
    private final Handler main;
    private final Object connectionLock = new Object();
    private final Object outputLock = new Object();
    private final AtomicBoolean connecting = new AtomicBoolean();
    private final AtomicInteger pendingPackets = new AtomicInteger();
    private final AtomicLong txFrames = new AtomicLong();
    private final AtomicLong rxFrames = new AtomicLong();
    private volatile Socket socket;
    private volatile DataOutputStream output;
    private volatile boolean opened;
    private volatile boolean released;
    private volatile boolean requestedClose;
    private volatile boolean initialized;
    private int reconnectPeriod = 6000;
    private int reconnectAttempts = 40;
    private int reconnectDelay = 2000;

    public GeneralHost(Context context, LinkParam parameter) {
        super(context);
        this.mLinkParam = parameter;
        this.mMaxPacketLength = parameter.getMtu();
        this.main = new Handler(context.getMainLooper());
    }

    public long getTxFrameCount() { return txFrames.get(); }
    public long getRxFrameCount() { return rxFrames.get(); }
    @Override public boolean isOpened() { return opened; }
    @Override public boolean openBus() { return beginConnect(false); }
    @Override public boolean reopen() {
        if (!getReopenFlag()) return false;
        return beginConnect(true);
    }

    private boolean beginConnect(boolean retry) {
        if (!Boolean.getBoolean("hr.bridge.allowNetwork")) {
            Events.emit("network_disabled", "Construct-only mode permits no connections");
            return false;
        }
        if (released || opened || !connecting.compareAndSet(false,true)) return false;
        int port = Integer.getInteger("hr.bridge.port", -1);
        if (port < 1 || port > 65535) {
            connecting.set(false);
            Events.emit("transport_error", "hr.bridge.port must be 1..65535");
            return false;
        }
        if (!System.getProperty("hr.bridge.token", "").matches("[0-9a-fA-F]{32}")) {
            connecting.set(false);
            Events.emit("transport_error", "A 32-hex session token is required");
            return false;
        }
        requestedClose=false;
        Thread worker=new Thread(() -> connectWorker(port,retry),"hr-tcp-connect");
        worker.setDaemon(true);
        worker.start();
        return true;
    }

    private void connectWorker(int port, boolean retry) {
        IOException last=null;
        if (retry && reconnectDelay>0) SystemClock.sleep(reconnectDelay);
        int attempts=retry?reconnectAttempts:1;
        boolean transportWasReady=false;
        try {
            for(int attempt=0;attempt<attempts && !released && !requestedClose;attempt++) {
                Socket candidate=new Socket();
                try {
                    candidate.connect(new InetSocketAddress(InetAddress.getByName("127.0.0.1"),port),5000);
                    candidate.setTcpNoDelay(true);
                    candidate.setSoTimeout(20000);
                    DataOutputStream candidateOutput=new DataOutputStream(candidate.getOutputStream());
                    candidateOutput.write((System.getProperty("hr.bridge.token")+"\n").getBytes(StandardCharsets.US_ASCII));
                    candidateOutput.flush();
                    DataInputStream input=new DataInputStream(candidate.getInputStream());
                    if(input.readInt()!=0) throw new IOException("Bridge did not send transport-ready marker");
                    candidate.setSoTimeout(0);
                    synchronized(connectionLock) {
                        if(released || requestedClose) throw new IOException("Connection cancelled");
                        socket=candidate;
                        output=candidateOutput;
                        opened=true;
                        initialized=false;
                    }
                    transportWasReady=true;
                    connecting.set(false);
                    Events.emit("transport_connected", "loopback bridge ready");
                    main.post(() -> { if(socket==candidate && opened) mHostStateListenerMgr.onHostConnected(); });
                    readFrames(candidate,input);
                    return;
                } catch(IOException failure) {
                    last=failure;
                    try { candidate.close(); } catch(IOException ignored) {}
                    if(transportWasReady) {
                        disconnected(candidate,failure.toString());
                        return;
                    }
                    if(attempt+1<attempts && !released && !requestedClose) SystemClock.sleep(reconnectPeriod);
                }
            }
        } finally { if(!transportWasReady) connecting.set(false); }
        if(!released && !requestedClose) {
            Events.emit("transport_error", last==null?"Connection unavailable":last.toString());
            main.post(() -> mHostStateListenerMgr.onHostError(-1000));
        }
    }

    @Override public boolean init() {
        Socket current=socket;
        if(!opened || current==null) return false;
        synchronized(connectionLock) {
            if(initialized) return true;
            initialized=true;
        }
        main.postDelayed(() -> {
            if(socket==current && opened) {
                Events.emit("transport_initialized", "RFCOMM stream ready; no application handshake synthesized");
                mHostStateListenerMgr.onHostInitialized();
            }
        },1);
        return true;
    }

    private static void validateFrame(byte[] frame) throws IOException {
        if(frame==null || frame.length<6 || frame.length>MAX_FRAME) throw new IOException("Invalid RACE frame size");
        int channel=frame[0]&255;
        int declared=(frame[2]&255)|((frame[3]&255)<<8);
        if((channel!=5 && channel!=7 && channel!=21) || declared+4!=frame.length)
            throw new IOException("Invalid RACE frame boundary");
    }

    private void readFrames(Socket expected, DataInputStream input) throws IOException {
        try {
            while(opened && socket==expected && !released) {
                int length=input.readInt();
                if(length<6 || length>MAX_FRAME) throw new IOException("Invalid bridge frame length "+length);
                byte[] frame=new byte[length];
                input.readFully(frame);
                validateFrame(frame);
                if(pendingPackets.incrementAndGet()>128) {
                    pendingPackets.decrementAndGet();
                    throw new IOException("SDK receive queue exceeded its bound");
                }
                rxFrames.incrementAndGet();
                main.post(() -> {
                    // Preserve receive order across EOF: a final ACK queued before
                    // disconnect must reach the engine before onHostDisconnected.
                    try { if(!released) mHostDataListenerMgr.onHostPacketReceived(frame); }
                    finally { pendingPackets.decrementAndGet(); }
                });
            }
        } catch(EOFException end) {
            disconnected(expected,"bridge EOF");
        } finally {
            if(socket==expected) disconnected(expected,"reader ended");
        }
    }

    @Override public boolean send(byte[] frame) {
        Socket current=socket;
        try {
            validateFrame(frame);
            synchronized(outputLock) {
                if(!opened || current==null || current!=socket || output==null) return false;
                output.writeInt(frame.length);
                output.write(frame);
                output.flush();
                txFrames.incrementAndGet();
            }
            return true;
        } catch(IOException failure) {
            Events.emit("transport_error", failure.toString());
            if(current!=null) disconnected(current,"send failed");
            return false;
        }
    }

    @Override public void sendToScheduler(TxScheduler.ITxScheduledData data) {
        // The SDK's original scheduler decides when getData() is called.
        mTxScheduler.scheduleData(data);
    }
    @Override public void unlockScheduler(String key) { mTxScheduler.notifyScheduleComplete(key); }

    private void disconnected(Socket expected, String reason) {
        boolean notify=false;
        synchronized(connectionLock) {
            if(socket==expected) {
                notify=opened;
                opened=false;
                initialized=false;
                socket=null;
                output=null;
            }
        }
        try { expected.close(); } catch(IOException ignored) {}
        if(notify) {
            Events.emit("transport_disconnected",reason);
            main.post(() -> {
                if(!released) {
                    mTxScheduler.clear();
                    mHostStateListenerMgr.onHostDisconnected();
                }
            });
        }
    }

    @Override public boolean closeBus() {
        requestedClose=true;
        Socket current=socket;
        if(current!=null) disconnected(current,"requested close");
        return true;
    }
    @Override public void releaseResource() {
        released=true;
        closeBus();
        mTxScheduler.clear();
        main.removeCallbacksAndMessages(null);
    }
    @Override public void setReconnectParam(int periodMS,int maxLoopCount,int reconnectDelayMS) {
        if(periodMS<1 || maxLoopCount<1 || maxLoopCount>120 || reconnectDelayMS<0)
            throw new IllegalArgumentException("Invalid reconnect limits");
        reconnectPeriod=periodMS;
        reconnectAttempts=maxLoopCount;
        reconnectDelay=reconnectDelayMS;
    }
}
