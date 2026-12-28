package com.hypergryph.arknights.game.autochessBattle;

import io.netty.buffer.ByteBuf;
import io.netty.channel.ChannelInboundHandlerAdapter;
import io.netty.channel.embedded.EmbeddedChannel;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.HexFormat;
import java.util.concurrent.TimeUnit;

/** Opt-in offline probe against the pinned original JAR; never opens a listener.
 * Run from a private directory containing replay/act3autochess_battle_replay_4p.bin.
 * config.json must contain {"server":{"enableServer":false}} for static initialization.
 * No payload or account data is printed. A successful load grants no gameplay GO.
 */
public final class SiegeReplayProbe {
    /** Verify the pinned scheduler and outbound encoder without opening a network endpoint. */
    private static String checkWire(AutoChessBattleServer.Replay.Data d) throws Exception {
        var digest = MessageDigest.getInstance("SHA-256");
        var sink = new ChannelInboundHandlerAdapter();
        var channel = new EmbeddedChannel(new AutoChessBattleServer.Encoder(), sink);
        int count = 0;
        long bytes = 0;
        try {
            channel.freezeTime();
            // Use the unchanged template. The corresponding Python comparison also has no room context.
            AutoChessBattleServer.Replay.start(channel.pipeline().context(sink), d, "synthetic-probe", null);
            for (int[] frame : d.frames) {
                int op = frame[0], offset = frame[1], size = frame[2];
                if (op == 2 || op == 6 || op == 320 || op == 328) continue;
                if (count > 0) {
                    // Check immediately before, then exactly at, each fixed-clock deadline.
                    channel.advanceTimeBy(TimeUnit.MILLISECONDS.toNanos(100) - 1, TimeUnit.NANOSECONDS);
                    channel.runScheduledPendingTasks();
                    if (!channel.outboundMessages().isEmpty()) throw new AssertionError("wire_early");
                    channel.advanceTimeBy(1, TimeUnit.NANOSECONDS);
                }
                channel.runScheduledPendingTasks();
                channel.runPendingTasks();
                channel.checkException();
                ByteBuf wire = channel.readOutbound();
                if (wire == null) throw new AssertionError("wire_missing");
                try {
                    if (wire.readableBytes() != size + 8) throw new AssertionError("wire_length");
                    byte[] msg = new byte[wire.readableBytes()];
                    wire.getBytes(wire.readerIndex(), msg);
                    if (wire.readInt() != size || wire.readInt() != op) throw new AssertionError("wire_header");
                    if (!Arrays.equals(msg, 8, msg.length, d.bytes, offset, offset + size)) {
                        throw new AssertionError("wire_payload");
                    }
                    digest.update(msg);
                    bytes += msg.length;
                } finally {
                    wire.release();
                }
                if (!channel.outboundMessages().isEmpty()) throw new AssertionError("wire_duplicate");
                count++;
            }
            // Every recording frame, even one that should have been filtered, is now past due.
            channel.advanceTimeBy(100L * d.frames.size(), TimeUnit.MILLISECONDS);
            channel.runScheduledPendingTasks();
            channel.checkException();
            if (count == 0 || !channel.outboundMessages().isEmpty()) throw new AssertionError("wire_count");
        } finally {
            channel.finishAndReleaseAll();
        }
        return "{\"verified_frames\":" + count + ",\"verified_bytes\":" + bytes
                + ",\"final_time_ns\":" + (count - 1L) * 100_000_000L
                + ",\"ordered_wire_sha256\":\"" + HexFormat.of().formatHex(digest.digest()) + "\"}";
    }

    public static void main(String[] args) throws Exception {
        AutoChessBattleServer.Replay.Data d = AutoChessBattleServer.Replay.pick(4, "synthetic-probe");
        if (d == null || d.nPlayers != 4 || !d.selfCheckOk || d.op300 == null) {
            throw new AssertionError("fixed_4p_initialization_rejected");
        }
        if (!Arrays.equals(d.op300, Op300.rebuildStrict(d.op300, null, "synthetic-probe"))) {
            throw new AssertionError("initialization_round_trip_failed");
        }
        int end = 0;
        for (int[] frame : d.frames) {
            if (frame[1] != end + 8) throw new AssertionError("frame_gap");
            end = frame[1] + frame[2];
        }
        if (end != d.bytes.length) throw new AssertionError("trailing_bytes");
        String wire = checkWire(d);
        System.out.println("{\"loader_pass\":true,\"players\":" + d.nPlayers
                + ",\"frames\":" + d.frames.size() + ",\"op300_self_check\":true,"
                + "\"fixed_100ms_clock\":" + wire + ",\"identity_rewrite\":false,"
                + "\"op300_round_trip\":true,\"client_replay_executed\":false,"
                + "\"production_hooks_verified\":false,\"go_configurations\":[]}");
    }
}
