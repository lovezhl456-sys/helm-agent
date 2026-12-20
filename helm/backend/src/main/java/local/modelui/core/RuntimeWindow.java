package local.modelui.core;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.Arrays;

/** 最近的耗时样本只保存在本进程，未取样的分位数保留为 null。 */
public final class RuntimeWindow {
    private final long[] values=new long[1024];
    private long count;
    public void since(long beginNanos){add((System.nanoTime()-beginNanos)/1_000_000);}
    public synchronized void add(long ms){values[(int)(count++%values.length)]=Math.max(0,ms);}
    public synchronized ObjectNode summary(){
        int n=(int)Math.min(count,values.length);
        var points=Arrays.copyOf(values,n);
        Arrays.sort(points);
        var out=J.obj("count",count,"sampleSize",n);
        for(int p:new int[]{50,95,99,100})out.set(p==100?"max":"p"+p,J.tree(n==0?null:points[(p*n-1)/100]));
        return out;
    }
}
