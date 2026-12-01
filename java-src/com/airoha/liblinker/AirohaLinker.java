package com.airoha.liblinker;

import android.content.Context;
import com.airoha.liblinker.constant.LinkTypeEnum;
import com.airoha.liblinker.host.AbstractHost;
import com.airoha.liblinker.host.GeneralHost;
import com.airoha.liblinker.host.HostStateListener;
import com.airoha.liblinker.model.GattLinkParam;
import com.airoha.liblinker.model.LinkParam;
import com.airoha.liblinker.model.SppLinkParam;
import com.airoha.liblinker.transport.AbstractTransport;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

/** Desktop host registry. No Bluetooth API or protocol-stage implementation. */
public final class AirohaLinker {
    private final Context context;
    private final ConcurrentHashMap<String,GeneralHost> hosts=new ConcurrentHashMap<>();
    public AirohaLinker(Context context) { this.context=context; }
    public Context getContext() { return context; }
    public void attachHost(GeneralHost host) { hosts.put(host.getLinkParam().getLinkAddress(),host); }
    public AbstractHost getHost(String address) { return hosts.get(address); }
    public boolean isConnected(String address) { GeneralHost host=hosts.get(address); return host!=null && host.isOpened(); }
    public GeneralHost connect(SppLinkParam parameter,HashMap<String,HostStateListener> listeners) {
        return connectSpp(parameter,listeners);
    }
    public GeneralHost connect(GattLinkParam parameter,HashMap<String,HostStateListener> listeners) {
        throw new UnsupportedOperationException("This desktop adapter supports the verified RFCOMM transport only");
    }
    private GeneralHost connectSpp(LinkParam parameter,HashMap<String,HostStateListener> listeners) {
        GeneralHost host=hosts.computeIfAbsent(parameter.getLinkAddress(),ignored -> new GeneralHost(context,parameter));
        host.updateLinkParam(parameter);
        for(Map.Entry<String,HostStateListener> entry:listeners.entrySet()) host.addHostStateListener(entry.getKey(),entry.getValue());
        if(!host.isOpened()) host.openBus();
        return host;
    }
    public boolean init(String address) { GeneralHost host=hosts.get(address); return host!=null && host.init(); }
    public boolean disconnect(String address) {
        GeneralHost host=hosts.get(address);
        if(host==null) return false;
        host.setReopenFlag(false);
        return host.closeBus();
    }
    public boolean addHostListener(String address,String name,HostStateListener listener) {
        GeneralHost host=hosts.get(address); return host!=null && host.addHostStateListener(name,listener);
    }
    public boolean removeHostListener(String address,String name) {
        GeneralHost host=hosts.get(address); return host!=null && host.removeHostStateListener(name);
    }
    public LinkTypeEnum getLinkType(String address) {
        GeneralHost host=hosts.get(address); return host==null?LinkTypeEnum.UNKNOWN:host.getLinkParam().getLinkType();
    }
    public void changeTransport(String address,AbstractTransport.Type type) {
        GeneralHost host=hosts.get(address); if(host!=null) host.changeTransport(type);
    }
    public boolean send(String address,byte[] bytes) { GeneralHost host=hosts.get(address); return host!=null && host.send(bytes); }
    public void releaseResource(String address) {
        GeneralHost host=hosts.remove(address);
        if(host==null) return;
        host.clearAllHostDataListener();
        host.clearAllHostStateListener();
        host.setReopenFlag(false);
        host.releaseResource();
    }
    public void releaseAllResource() { for(String address:hosts.keySet()) releaseResource(address); }
}
