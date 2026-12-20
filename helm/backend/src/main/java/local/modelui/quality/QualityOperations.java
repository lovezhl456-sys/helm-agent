package local.modelui.quality;

import com.fasterxml.jackson.databind.node.ObjectNode;
import local.modelui.core.ApiError;
import local.modelui.quality.inspection.QualityInspection;
import local.modelui.quality.inspection.QualityOutcomes;
import local.modelui.quality.inspection.QualityPolicy;
import local.modelui.quality.runtime.QualityRuntime;
import local.modelui.quality.traffic.QualityExperiments;

/** 运营入口。需要网络的任务只在持久化领取后执行。 */
final class QualityOperations {
    private final QualityRuntime q;
    private final QualityInspection inspection;
    private final QualityOutcomes outcomes;
    private final QualityExperiments experiments;

    QualityOperations(QualityRuntime q) {
        this.q=q;
        outcomes=new QualityOutcomes(q);
        inspection=new QualityInspection(q,outcomes);
        experiments=new QualityExperiments(q);
    }

    ObjectNode handle(int op,ObjectNode b) throws Exception {
        return switch(op){
            case 6,12,13,14 -> inspection.handle(op,b);
            case 7,8,9,10,11 -> QualityPolicy.handle(q,op,b);
            case 15,16,17 -> outcomes.handle(op,b);
            case 32,33,34,35,36,37,39,40,41,42,43,44 -> experiments.handle(op,b);
            default -> throw new ApiError(404,"RESOURCE_NOT_FOUND","没有此质量操作。");
        };
    }
    void tick()throws Exception{
        inspection.collect();
        outcomes.scan();
    }

    // 停用深检不影响到期补查、规则巡检与紧急停流。
    void query(){outcomes.query();}
    void deep(){inspection.deep();}
}
