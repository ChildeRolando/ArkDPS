package com.hypergryph.arknights.game.autochessBattle;

/** Opt-in offline probe against the pinned original JAR; never opens a listener.
 * Run from a private directory containing replay/act3autochess_battle_replay_4p.bin.
 * config.json must contain {"server":{"enableServer":false}} for static initialization.
 * No payload or account data is printed. A successful load grants no gameplay GO.
 */
public final class SiegeReplayProbe {
    public static void main(String[] args) {
        AutoChessBattleServer.Replay.Data d = AutoChessBattleServer.Replay.pick(4, "synthetic-probe");
        if (d == null || d.nPlayers != 4 || !d.selfCheckOk || d.op300 == null) {
            throw new AssertionError("fixed_4p_initialization_rejected");
        }
        if (!java.util.Arrays.equals(d.op300, Op300.rebuildStrict(d.op300, null, "synthetic-probe"))) {
            throw new AssertionError("initialization_round_trip_failed");
        }
        int end = 0;
        for (int[] frame : d.frames) {
            if (frame[1] != end + 8) throw new AssertionError("frame_gap");
            end = frame[1] + frame[2];
        }
        if (end != d.bytes.length) throw new AssertionError("trailing_bytes");
        System.out.println("{\"loader_pass\":true,\"players\":" + d.nPlayers
                + ",\"frames\":" + d.frames.size() + ",\"op300_self_check\":true,"
                + "\"op300_round_trip\":true,\"client_replay_executed\":false,"
                + "\"production_hooks_verified\":false,\"go_configurations\":[]}");
    }
}
