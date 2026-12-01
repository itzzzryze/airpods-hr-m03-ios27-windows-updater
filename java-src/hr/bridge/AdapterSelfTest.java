package hr.bridge;

import android.content.Context;
import android.os.Handler;
import com.airoha.liblinker.host.GeneralHost;
import com.airoha.liblinker.host.HostDataListener;
import com.airoha.liblinker.host.HostStateListener;
import com.airoha.liblinker.host.TxScheduler;
import com.airoha.liblinker.model.SppLinkParam;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

/** Local transport regression tests; never connects to Bluetooth or starts FOTA. */
public final class AdapterSelfTest {
    private static void require(boolean passed,String description) {
        if(!passed) throw new AssertionError(description);
    }
    public static void main(String[] args) throws Exception {
        final String token="0123456789abcdef0123456789abcdef";
        final byte[] request={5,0x5a,2,0,1,3};
        final byte[] reply={5,0x5b,3,0,1,3,0};
        AtomicReference<Throwable> serverFailure=new AtomicReference<>();
        CountDownLatch initialized=new CountDownLatch(1),disconnected=new CountDownLatch(1);
        CountDownLatch loopBlocked=new CountDownLatch(1),releaseLoop=new CountDownLatch(1);
        List<String> order=Collections.synchronizedList(new ArrayList<>());
        try(ServerSocket server=new ServerSocket(0,1,InetAddress.getByName("127.0.0.1"))) {
            server.setSoTimeout(5000);
            Thread peer=new Thread(() -> {
                try(Socket socket=server.accept()) {
                    socket.setSoTimeout(5000);
                    DataInputStream input=new DataInputStream(socket.getInputStream());
                    DataOutputStream output=new DataOutputStream(socket.getOutputStream());
                    require(new String(input.readNBytes(33),StandardCharsets.US_ASCII).equals(token+"\n"),"Nonce handshake changed");
                    output.writeInt(0);
                    output.flush();
                    require(input.readInt()==request.length,"Outgoing frame length changed");
                    require(java.util.Arrays.equals(input.readNBytes(request.length),request),"Outgoing frame bytes changed");
                    // Deliberate fragmentation, followed immediately by EOF.
                    output.writeInt(reply.length);
                    for(byte b:reply) { output.writeByte(b); output.flush(); }
                } catch(Throwable failure) { serverFailure.set(failure); }
            },"adapter-test-peer");
            peer.start();
            System.setProperty("hr.bridge.allowNetwork","true");
            System.setProperty("hr.bridge.port",Integer.toString(server.getLocalPort()));
            System.setProperty("hr.bridge.token",token);
            Context context=new Context();
            GeneralHost host=new GeneralHost(context,new SppLinkParam("02:00:00:00:00:01"));
            host.addHostStateListener("test",new HostStateListener() {
                public void onHostConnected() { host.init(); }
                public void onHostInitialized() { initialized.countDown(); }
                public void onHostWaitingConnectable() {}
                public void onHostError(int code) { order.add("ERROR="+code); disconnected.countDown(); }
                public void onHostDisconnected() { order.add("DISCONNECTED"); disconnected.countDown(); }
            });
            host.addHostDataListener("test",new HostDataListener() {
                public boolean onHostPacketReceived(byte[] frame) {
                    require(java.util.Arrays.equals(frame,reply),"Incoming frame bytes changed");
                    order.add("ACK");
                    return true;
                }
                public void onHostScheduleTimeout(TxScheduler.ITxScheduledData data) { order.add("SCHEDULER_TIMEOUT"); }
            });
            try {
                require(host.openBus(),"Could not open loopback test transport");
                require(initialized.await(5,TimeUnit.SECONDS),"Initialization callback absent");
                new Handler(context.getMainLooper()).post(() -> {
                    loopBlocked.countDown();
                    try { require(releaseLoop.await(5,TimeUnit.SECONDS),"Test loop release timed out"); }
                    catch(InterruptedException interrupted) { throw new RuntimeException(interrupted); }
                });
                require(loopBlocked.await(5,TimeUnit.SECONDS),"Loop did not block");
                require(host.send(request),"Could not send test request");
                peer.join(5000);
                require(!peer.isAlive(),"Test peer did not complete");
                long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(3);
                while(host.isOpened() && System.nanoTime()<deadline) Thread.sleep(5);
                require(!host.isOpened(),"EOF did not close the transport");
                releaseLoop.countDown();
                require(disconnected.await(5,TimeUnit.SECONDS),"Disconnect callback absent");
                require(serverFailure.get()==null,"Peer failed: "+serverFailure.get());
                require(order.equals(List.of("ACK","DISCONNECTED")),"ACK was lost or reordered across EOF: "+order);
                require(host.getTxFrameCount()==1 && host.getRxFrameCount()==1,"Frame accounting changed");
            } finally {
                releaseLoop.countDown();
                host.releaseResource();
            }
        }
        Events.emit("ADAPTER_TEST_PASSED","Nonce; readiness; byte-exact fragmented frame forwarding; queued ACK delivered before EOF callback");
    }
}
