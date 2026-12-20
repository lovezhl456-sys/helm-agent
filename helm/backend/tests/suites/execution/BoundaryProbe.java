package local.modelui.persistence;

import com.fasterxml.jackson.databind.JsonNode;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.concurrent.Executors;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.execution.trace.CallTrace;

/** 直接使用构建包的事务实现和 SQLite 迁移，不启动应用或连接外部数据库。 */
public final class BoundaryProbe {
    private static void require(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
    }

    private static final class Guard implements Db.WriteGuard {
        private boolean denied;

        @Override
        public void check(Connection c) throws SQLException {
            if (!denied) return;
            // 在拒绝之前落一条标记。如果权限检查被移到事务之外，测试就能看到这条残留。
            Db.exec(c, "INSERT INTO event_projection(seq,kind) VALUES(0,'denied')");
            throw new ApiError(403, "TEST_DENIED", "模拟写权限已撤销");
        }
    }

    private static Db store(Path dir, String runId, Guard guard) throws Exception {
        Db db = new Db(dir, (connection, run, kind) -> {
            require(runId.equals(run), "不应调用另一实例的观察器");
            var event = Db.one(connection,
                    "SELECT seq FROM run_events WHERE run_id=? ORDER BY seq DESC LIMIT 1", run);
            require(event != null, "观察器应在同一事务内看到事件");
            Db.exec(connection, "INSERT INTO event_projection(seq,kind) VALUES(?,?)", event.get("seq").asLong(), kind);
            if ("abort".equals(kind)) throw new SQLException("模拟观察器写入后失败");
        }, guard);

        db.tx(c -> {
            Db.exec(c, "CREATE TABLE event_projection(seq INTEGER PRIMARY KEY NOT NULL, kind TEXT)");
            Db.exec(c, """
                    INSERT INTO runs(id,idempotency_key,request_hash,graph_hash,name,graph_json,input_text,engine_version,
                                     model_profile_json,status,created_ms,queued_ms,updated_ms)
                    VALUES(?,?, 'q','g','example','{}','hello','v1','{}','queued',1,1,1)
                    """, runId, runId);
            return null;
        });
        return db;
    }

    private static long emit(Connection c, String run, String kind) throws SQLException {
        return Db.event(c, run, kind, null, null, J.obj());
    }

    private static void verify(Db db, int events, int notifications) {
        require(db.changes() == notifications, "应在每次有事件的事务提交后通知一次");
        db.read(c -> {
            var state = Db.one(c, """
                    SELECT last_seq, (SELECT COUNT(*) FROM run_events) AS raw,
                           (SELECT COUNT(*) FROM event_projection) AS projected,
                           (SELECT COUNT(*) FROM event_projection p
                            JOIN run_events r ON r.seq=p.seq AND r.kind=p.kind) AS matched
                    FROM runs
                    """);
            require(state.path("last_seq").asInt(-1) == events, "回滚不能消耗事件序号");
            require(state.path("raw").asInt(-1) == events, "原始事件数量不符");
            require(state.path("projected").asInt(-1) == events, "观察器写入未随事务提交或回滚");
            require(state.path("matched").asInt(-1) == events, "观察器记录的事件与原始事件不符");
            return null;
        });
    }

    private static void deniedWrite(Db db, Guard guard) {
        guard.denied = true;
        try {
            db.tx(c -> {
                throw new AssertionError("拒绝访问后不能进入业务写操作");
            });
            throw new AssertionError("写权限拒绝不能被当作成功");
        } catch (ApiError error) {
            require(error.status == 403 && "TEST_DENIED".equals(error.code), "写权限拒绝应原样传播");
        } finally {
            guard.denied = false;
        }
        verify(db, 0, 0);
    }

    private static void observerRollback(Db db) {
        try {
            db.tx(c -> emit(c, "a", "abort"));
            throw new AssertionError("观察器失败后事务仍提交");
        } catch (ApiError error) {
            require("STORE_UNAVAILABLE".equals(error.code), "观察器写入失败须映射为存储错误");
        }
        verify(db, 0, 0);
    }

    private static void nestedCommand(Db first, Db other) {
        first.command(c -> {
            require(emit(c, "a", "queue") == 1, "事件序号必须从一开始");
            first.tx(nested -> {
                require(c == nested, "命令内的领域操作应复用同一连接");
                return emit(nested, "a", "nested");
            });
            require(first.changes() == 0, "外层命令提交前不应唤醒订阅者");

            // 在同一线程上交错写两个库。内层提交不能覆盖外层待通知的序号。
            other.tx(inner -> emit(inner, "b", "separate"));
            require(emit(c, "a", "complete") == 3, "须恢复外层观察器及序号");
            return null;
        });
        verify(first, 3, 1);
        verify(other, 1, 1);
    }

    private static void businessRollback(Db db) {
        var rejection = new IllegalStateException("模拟观察器成功后的业务失败");
        try {
            db.tx(c -> {
                emit(c, "a", "after-listener");
                throw rejection;
            });
            throw new AssertionError("业务失败后事务仍提交");
        } catch (IllegalStateException error) {
            require(error == rejection, "业务异常不应被观察器替换");
        }
        verify(db, 3, 1);
        db.tx(c -> emit(c, "a", "after-rollback"));
        verify(db, 4, 2);
    }

    private static void recordCall() {
        try (var attempt = CallTrace.begin("mcp", "lookup", J.obj(), 1)) {
            attempt.link("request-1");
            attempt.finish(null, null);
        }
    }

    private static void assertUntracked() {
        require(!CallTrace.online(), "普通运行或复用线程不应带入上个请求的上下文");
        recordCall();
    }

    private static void callScopes() throws Exception {
        // 同一线程先异常退出一个节点，再执行新请求。外层记录器不能泄漏到线程池。
        try (var worker = Executors.newSingleThreadExecutor();
             var outer = CallTrace.open((type, target, input, round) -> {
                 throw new AssertionError("不该使用主线程的记录器");
             })) {
            worker.submit(() -> {
                assertUntracked();
                int[] receipts = new int[3];
                CallTrace.Recorder recorder = (type, target, input, round) -> new CallTrace.Attempt() {
                    public void link(String id) { receipts[0]++; }
                    public void finish(JsonNode result, ApiError error) { receipts[1]++; }
                    public void close() { receipts[2]++; }
                };
                var failure = new IllegalStateException("模拟节点异常");
                try (var active = CallTrace.open(recorder)) {
                    require(CallTrace.online(), "进入调用作用域后记录器须生效");
                    recordCall();
                    try (var ignored = CallTrace.untracked()) {
                        assertUntracked();
                    }
                    require(CallTrace.online(), "退出内层作用域后应恢复外层记录器");
                    recordCall();
                    throw failure;
                } catch (IllegalStateException observed) {
                    require(observed == failure, "清理时不能覆盖原异常");
                }
                for (int count : receipts) require(count == 2, "空调用不能污染外层证据");
            }).get();
            worker.submit(BoundaryProbe::assertUntracked).get();
            require(CallTrace.online(), "工作线程退出后不能清除主线程作用域");
        }
        assertUntracked();
    }

    public static void main(String[] args) throws Exception {
        callScopes();
        Path root = Path.of(args[0]);
        Guard guard = new Guard();
        try (var first = store(root.resolve("a"), "a", guard); var other = store(root.resolve("b"), "b", new Guard())) {
            verify(first, 0, 0);
            deniedWrite(first, guard);
            observerRollback(first);
            nestedCommand(first, other);
            businessRollback(first);
        }
    }
}
