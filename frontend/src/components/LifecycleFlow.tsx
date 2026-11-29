import React from "react";

interface LifecycleFlowProps {
  status: string;
  hasSlotData: boolean;
  committedCount: number;
  blockTxCount: number;
}

const STAGES = [
  { num: "01", label: "Tx Arrival" },
  { num: "02", label: "Mempool Queue" },
  { num: "03", label: "Proposer Lottery" },
  { num: "04", label: "Block Assembly" },
  { num: "05", label: "Ledger Validation" },
  { num: "06", label: "Raw-Stake 2/3 Vote" },
  { num: "07", label: "Ledger Commit" },
];

export const LifecycleFlow: React.FC<LifecycleFlowProps> = ({
  status,
  hasSlotData,
  committedCount,
  blockTxCount,
}) => {
  let activeIndex = -1;
  if (hasSlotData) {
    if (committedCount > 0) activeIndex = 6;
    else if (blockTxCount > 0) activeIndex = 5;
    else activeIndex = 3;
  } else if (status === "warmup" || status === "starting") {
    activeIndex = 2;
  }

  return (
    <div className="lifecycle-strip" aria-label="V2 transaction processing lifecycle">
      {STAGES.map((stage, idx) => {
        const isActive = activeIndex >= 0 && idx <= activeIndex;
        return (
          <div key={stage.num} className={`lifecycle-step ${isActive ? "active" : ""}`}>
            <span className="lifecycle-step-num">{stage.num}</span>
            <strong>{stage.label}</strong>
          </div>
        );
      })}
    </div>
  );
};
