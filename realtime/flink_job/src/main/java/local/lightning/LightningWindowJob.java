package local.lightning;

import java.io.Serializable;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneId;
import java.util.*;
import org.apache.flink.api.common.eventtime.*;
import org.apache.flink.api.common.restartstrategy.RestartStrategies;
import org.apache.flink.api.common.serialization.SimpleStringSchema;
import org.apache.flink.api.common.state.*;
import org.apache.flink.api.common.typeinfo.Types;
import org.apache.flink.configuration.Configuration;
import org.apache.flink.connector.base.DeliveryGuarantee;
import org.apache.flink.connector.kafka.sink.*;
import org.apache.flink.connector.kafka.source.KafkaSource;
import org.apache.flink.connector.kafka.source.enumerator.initializer.OffsetsInitializer;
import org.apache.flink.streaming.api.CheckpointingMode;
import org.apache.flink.streaming.api.datastream.SingleOutputStreamOperator;
import org.apache.flink.streaming.api.environment.StreamExecutionEnvironment;
import org.apache.flink.streaming.api.functions.KeyedProcessFunction;
import org.apache.flink.util.Collector;
import org.apache.flink.util.OutputTag;

import org.apache.flink.shaded.jackson2.com.fasterxml.jackson.databind.*;
import org.apache.flink.shaded.jackson2.com.fasterxml.jackson.databind.node.ObjectNode;

/** Single-partition teaching replay, checkpointed deduplication and event-time timers. */
public final class LightningWindowJob {
    static final ObjectMapper JSON = new ObjectMapper();
    static final long STEP = 900000L;
    static final int CELLS = 4615;
    static final ZoneId ZONE = ZoneId.of("Asia/Shanghai");
    static final OutputTag<String> AUDIT = new OutputTag<>("audit", Types.STRING);
    static long timestamp(JsonNode n) { return OffsetDateTime.parse(n.required("event_time").asText()).toInstant().toEpochMilli(); }
    static String stamp(long t) { return Instant.ofEpochMilli(t).atZone(ZONE).toOffsetDateTime().toString(); }
    static String sha(String text) throws Exception {
        byte[] bytes=MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8));
        StringBuilder b=new StringBuilder(); for(byte x:bytes) b.append(String.format("%02x",x & 255)); return b.toString();
    }
    public static void main(String[] args) throws Exception {
        Map<String,String> p=new HashMap<>();
        if(args.length%2!=0) throw new IllegalArgumentException("Expected --name value pairs");
        for(int i=0;i<args.length;i+=2) p.put(args[i].substring(2),args[i+1]);
        String input=Objects.requireNonNull(p.get("input-topic")), output=Objects.requireNonNull(p.get("output-topic")), audit=Objects.requireNonNull(p.get("audit-topic"));
        if(!input.startsWith("lightning-events-step6-") || !output.startsWith("lightning-windows-step6-") || !audit.startsWith("lightning-audit-step6-")) throw new IllegalArgumentException("Only isolated step6 topics allowed");
        String brokers=p.getOrDefault("bootstrap","kafka:9092");
        StreamExecutionEnvironment env=StreamExecutionEnvironment.getExecutionEnvironment();
        env.setParallelism(1); env.enableCheckpointing(2000, CheckpointingMode.EXACTLY_ONCE);
        env.getCheckpointConfig().setCheckpointStorage("file:///checkpoints");
        env.getCheckpointConfig().setExternalizedCheckpointCleanup(
            org.apache.flink.streaming.api.environment.CheckpointConfig.ExternalizedCheckpointCleanup.RETAIN_ON_CANCELLATION);
        env.getCheckpointConfig().setCheckpointTimeout(120000); env.getCheckpointConfig().setMinPauseBetweenCheckpoints(500);
        env.getCheckpointConfig().setMaxConcurrentCheckpoints(1);
        env.setRestartStrategy(RestartStrategies.fixedDelayRestart(10,org.apache.flink.api.common.time.Time.seconds(2)));
        KafkaSource<String> source=KafkaSource.<String>builder().setBootstrapServers(brokers).setTopics(input)
            .setGroupId(Objects.requireNonNull(p.get("group"))).setStartingOffsets(OffsetsInitializer.earliest())
            .setValueOnlyDeserializer(new SimpleStringSchema()).build();
        long delay=Long.parseLong(p.getOrDefault("watermark-ms","900000"));
        boolean dailyEnd = Boolean.parseBoolean(p.getOrDefault("daily-end", "false"));
        WatermarkStrategy<String> wm=WatermarkStrategy.<String>forGenerator(c -> new ReplayWatermarks(delay, dailyEnd))
            .withTimestampAssigner((raw,previous) -> { try { return timestamp(JSON.readTree(raw)); } catch(Exception e) { throw new IllegalArgumentException(e); } });
        SingleOutputStreamOperator<String> result=env.fromSource(source,WatermarkStrategy.noWatermarks(),"step6-kafka-source").uid("step6-source")
            .assignTimestampsAndWatermarks(wm).uid("step6-watermarks")
            .keyBy(raw -> { try { return JSON.readTree(raw).required("run_id").asText(); } catch(Exception e) { throw new IllegalArgumentException(e); } },Types.STRING)
            .process(new AggregateReplay()).uid("step6-state");
        result.sinkTo(sink(brokers,output)).uid("step6-window-sink");
        result.getSideOutput(AUDIT).sinkTo(sink(brokers,audit)).uid("step6-audit-sink");
        env.execute("lightning-step6-"+p.get("group"));
    }
    static KafkaSink<String> sink(String brokers,String topic) {
        Properties p=new Properties(); p.setProperty("acks","all"); p.setProperty("enable.idempotence","true");
        return KafkaSink.<String>builder().setBootstrapServers(brokers).setKafkaProducerConfig(p)
            .setDeliveryGuarantee(DeliveryGuarantee.AT_LEAST_ONCE)
            .setRecordSerializer(KafkaRecordSerializationSchema.<String>builder().setTopic(topic)
                .setKeySerializationSchema(raw -> {
                    try { return JSON.readTree(raw).required("key").asText().getBytes(StandardCharsets.UTF_8); }
                    catch(Exception e) { throw new IllegalArgumentException(e); }
                }).setValueSerializationSchema(new SimpleStringSchema()).build()).build();
    }
    static final class ReplayWatermarks implements WatermarkGenerator<String>,Serializable {
        final long delay; long maximum=Long.MIN_VALUE+1000000;
        final boolean dailyEnd;
        ReplayWatermarks(long d, boolean daily) { delay=d; dailyEnd=daily; }
        public void onEvent(String raw,long time,WatermarkOutput out) {
            try {
                String type=JSON.readTree(raw).path("record_type").asText("EVENT");
                if(type.equals("END")) out.emitWatermark(new Watermark(dailyEnd ? time : Long.MAX_VALUE));
                else if(type.equals("EVENT")) { maximum=Math.max(maximum,time); out.emitWatermark(new Watermark(maximum-delay-1)); }
            } catch(Exception e) { throw new IllegalArgumentException(e); }
        }
        public void onPeriodicEmit(WatermarkOutput out) {}
    }
    public static class RunState implements Serializable {
        public long start,stop,unique,accepted,outside,duplicate,conflict,late,disorderAccepted,maxSeen;
        public boolean ended; public String dataVersion,sourceSha,beginSha;
        public RunState() {}
    }
    public static class CellState implements Serializable {
        public long count; public Double peak; public CellState() {}
    }
    public static class WindowSummary implements Serializable {
        public long count,cells; public String payloadSha; public WindowSummary() {}
    }
    static final class AggregateReplay extends KeyedProcessFunction<String,String,String> {
        transient ValueState<RunState> run;
        transient MapState<String,String> seen;
        transient MapState<Integer,CellState> pending;
        transient MapState<Integer,WindowSummary> closed;
        public void open(Configuration c) {
            run=getRuntimeContext().getState(new ValueStateDescriptor<>("run",RunState.class));
            seen=getRuntimeContext().getMapState(new MapStateDescriptor<>("event-fingerprints",String.class,String.class));
            pending=getRuntimeContext().getMapState(new MapStateDescriptor<>("pending-cells",Integer.class,CellState.class));
            closed=getRuntimeContext().getMapState(new MapStateDescriptor<>("closed-windows",Integer.class,WindowSummary.class));
        }
        public void processElement(String raw,Context ctx,Collector<String> out) throws Exception {
            JsonNode n=JSON.readTree(raw); String type=n.path("record_type").asText("EVENT"); RunState s=run.value();
            if(type.equals("BEGIN")) {
                if(s!=null) { if(!s.beginSha.equals(sha(raw))) throw new IllegalStateException("Conflicting BEGIN"); return; }
                s=new RunState(); s.start=timestamp(n); s.stop=OffsetDateTime.parse(n.required("end_exclusive").asText()).toInstant().toEpochMilli();
                if(s.stop-s.start!=96*STEP) throw new IllegalArgumentException("Expected exactly one day");
                if(!Instant.ofEpochMilli(s.start).atZone(ZONE).toLocalTime().equals(java.time.LocalTime.MIDNIGHT)) throw new IllegalArgumentException("BEGIN must be local midnight");
                s.dataVersion=n.required("data_version").asText(); s.sourceSha=n.required("source_sha256").asText(); s.beginSha=sha(raw); s.maxSeen=s.start;
                for(int i=0;i<96;i++) ctx.timerService().registerEventTimeTimer(s.start+(i+1)*STEP-1);
                ctx.timerService().registerEventTimeTimer(s.stop); run.update(s); audit(ctx,n,"BEGIN_ACK","initialized",s); return;
            }
            if(s==null) throw new IllegalStateException("Missing BEGIN");
            if(type.equals("BARRIER")) { audit(ctx,n,"BARRIER_ACK","phase consumed",s); return; }
            if(type.equals("END")) {
                if(s.unique!=n.required("expected_unique").asLong() || s.accepted!=n.required("expected_accepted").asLong()
                  || s.outside!=n.required("expected_outside").asLong() || s.late!=n.required("expected_late").asLong()
                  || s.duplicate!=n.required("expected_duplicate").asLong() || s.conflict!=n.required("expected_conflict").asLong()) throw new IllegalStateException("END counter mismatch");
                s.ended=true; run.update(s); audit(ctx,n,"END_ACK","counters verified",s); return;
            }
            if(!type.equals("EVENT") || s.ended) throw new IllegalStateException("Invalid record after END");
            if(!s.dataVersion.equals(n.required("data_version").asText()) || !s.sourceSha.equals(n.required("source_sha256").asText())) throw new IllegalArgumentException("Source mismatch");
            String id=n.required("event_id").asText(); TreeMap<String,JsonNode> fields=new TreeMap<>();
            n.fields().forEachRemaining(e -> { if(!List.of("replay_ts","run_id","fault_injection").contains(e.getKey())) fields.put(e.getKey(),e.getValue()); });
            String fingerprint=sha(JSON.writeValueAsString(fields)), previous=seen.get(id);
            if(previous!=null) {
                if(previous.equals(fingerprint)) { s.duplicate++; audit(ctx,n,"DUPLICATE_EVENT","identical business payload dropped",s); }
                else { s.conflict++; audit(ctx,n,"CONFLICT_EVENT","different payload quarantined",s); }
                run.update(s); return;
            }
            seen.put(id,fingerprint); s.unique++; long t=timestamp(n);
            if(t<s.start || t>=s.stop) throw new IllegalArgumentException("Event outside day");
            if(!n.required("in_grid").asBoolean()) { s.outside++; run.update(s); return; }
            int row=n.required("row").asInt(),col=n.required("col").asInt(),cell=n.required("cell_id").asInt();
            if(row<0||row>=65||col<0||col>=71||cell!=row*71+col) throw new IllegalArgumentException("Invalid grid");
            int window=(int)((t-s.start)/STEP);
            if(closed.contains(window) || s.start+(window+1)*STEP-1<=ctx.timerService().currentWatermark()) { s.late++; audit(ctx,n,"LATE_EVENT","closed window; excluded",s); run.update(s); return; }
            if(t<s.maxSeen) s.disorderAccepted++; s.maxSeen=Math.max(s.maxSeen,t);
            int key=window*CELLS+cell; CellState acc=pending.get(key); if(acc==null) acc=new CellState(); acc.count++;
            if(!n.required("current_ka").isNull()) { double v=Math.abs(n.required("current_ka").asDouble()); if(!Double.isFinite(v)) throw new IllegalArgumentException("Invalid current"); acc.peak=acc.peak==null?v:Math.max(acc.peak,v); }
            pending.put(key,acc); s.accepted++; run.update(s);
        }
        void audit(Context ctx,JsonNode n,String type,String detail,RunState s) throws Exception {
            ObjectNode r=JSON.createObjectNode(); String id=n.path("event_id").asText(n.path("phase").asText(type));
            r.put("key",ctx.getCurrentKey()+"/"+type+"/"+id+"/"+(s.unique+s.duplicate+s.conflict)); r.put("type",type); r.put("run_id",ctx.getCurrentKey()); r.put("event_id",id);
            r.put("detail",detail); r.put("unique",s.unique); r.put("accepted",s.accepted); r.put("watermark",ctx.timerService().currentWatermark()); r.set("input",n);
            ctx.output(AUDIT,JSON.writeValueAsString(r));
        }
        public void onTimer(long time,OnTimerContext ctx,Collector<String> out) throws Exception {
            RunState s=run.value();
            if(time==s.stop) {
                if(!s.ended) throw new IllegalStateException("Final watermark without valid END");
                for(int i=0;i<96;i++) {
                    WindowSummary ws=closed.get(i); if(ws==null) throw new IllegalStateException("Missing window summary");
                    ObjectNode r=base(ctx.getCurrentKey(),s,i); r.put("type","WINDOW_COMPLETE"); r.put("key",ctx.getCurrentKey()+"/complete/"+i);
                    r.put("window_complete",true); r.put("nonempty_cells",ws.cells); r.put("event_count",ws.count); r.put("cells_sha256",ws.payloadSha);
                    r.put("grid_rows",65); r.put("grid_cols",71); r.put("zero_cell_count",CELLS-ws.cells); r.put("zero_cell_peak","null"); out.collect(JSON.writeValueAsString(r));
                }
                ObjectNode done=JSON.createObjectNode(); done.put("key",ctx.getCurrentKey()+"/run-complete"); done.put("type","RUN_COMPLETE"); done.put("run_id",ctx.getCurrentKey()); done.put("windows",96); done.set("counters",JSON.valueToTree(s)); out.collect(JSON.writeValueAsString(done));
                seen.clear(); pending.clear(); closed.clear(); run.clear(); return;
            }
            int window=(int)((time+1-s.start)/STEP)-1; List<Integer> keys=new ArrayList<>();
            for(Integer k:pending.keys()) if(k/CELLS==window) keys.add(k); Collections.sort(keys);
            WindowSummary ws=new WindowSummary(); StringBuilder canon=new StringBuilder();
            for(Integer k:keys) {
                CellState acc=pending.get(k); int cell=k%CELLS; ObjectNode r=base(ctx.getCurrentKey(),s,window);
                r.put("type","CELL"); r.put("key",ctx.getCurrentKey()+"/"+window+"/"+cell+"/"+s.dataVersion); r.put("cell_id",cell); r.put("event_count",acc.count);
                if(acc.peak==null) r.putNull("max_abs_current_ka"); else r.put("max_abs_current_ka",acc.peak); r.put("window_complete",false);
                canon.append(cell).append(',').append(acc.count).append(',').append(acc.peak==null?"null":Double.toString(acc.peak)).append('\n');
                out.collect(JSON.writeValueAsString(r)); ws.count+=acc.count; ws.cells++; pending.remove(k);
            }
            ws.payloadSha=sha(canon.toString()); closed.put(window,ws);
        }
        ObjectNode base(String runId,RunState s,int i) {
            ObjectNode r=JSON.createObjectNode(); r.put("schema_version","step6-v1"); r.put("run_id",runId); r.put("window_index",i);
            r.put("window_start",stamp(s.start+i*STEP)); r.put("window_end",stamp(s.start+(i+1)*STEP)); r.put("data_version",s.dataVersion); r.put("source_sha256",s.sourceSha); return r;
        }
    }
}
