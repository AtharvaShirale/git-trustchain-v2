export const systems = [
  { label: "Traditional PoS", color: "#94A3B8" },
  { label: "TrustChain", color: "#4285F4" },
];

export const proposer = [
  ["100K", 66.785, 10.875], ["200K", 66.695, 10.694], ["300K", 66.815, 10.529],
  ["400K", 67.055, 10.555], ["500K", 66.882, 10.616], ["600K", 67.036, 10.673],
  ["700K", 66.921, 10.560], ["800K", 66.328, 10.686], ["900K", 66.946, 10.602],
  ["1M", 66.603, 10.501],
] as const;
export const proposerOverall = ["66.81%", "10.63%"];
export const proposerReduction = "84.09%";

export const consensus = [
  { label: "Valid", values: [98.34, 99.74] },
  { label: "Ordinary invalid", values: [1.76, 0.28] },
  { label: "Targeted invalid", values: [69.25, 10.88] },
];
export const quorum = 200 / 3;

export const distribution = [
  { label: "Honest", count: 760, values: [28.67, 88.92] },
  { label: "Biased", count: 100, values: [67.89, 10.55] },
  { label: "Always YES", count: 50, values: [1.77, 0.27] },
  { label: "Always NO", count: 50, values: [1.67, 0.26] },
];

export const trust = [
  { label: "Honest", color: "#4285F4", points: [[10000, "0.8381"], [17000, "0.9000"], [35000, "0.9500"], [174000, "0.9900"], [1010000, "0.998097"]] },
  { label: "Biased", color: "#7950C7", points: [[10000, "0.0515"], [11000, "0.0500"], [1010000, "0.0500"]] },
  { label: "Always YES", color: "#64748B", points: [[10000, "0.0981"], [11000, "0.0892"], [15000, "0.0655"], [20000, "0.0500"], [1010000, "0.0500"]] },
] as const;
export const trustFloor = 0.05;
export const finalHonestLabel = "0.9981";
export const roundTicks = [
  [10000, "10K"], [20000, "20K"], [50000, "50K"], [100000, "100K"], [500000, "500K"], [1010000, "1.01M"],
] as const;

export const models = [
  { label: "Initial model", color: "#94A3B8" },
  { label: "70K checkpoint", color: "#4285F4" },
  { label: "Final model", color: "#7950C7" },
];
export const accuracy = [
  { label: "Archived test", values: [99.32, 98.97, 98.29] },
  { label: "Early live data", values: [19.26, 100.00, 22.33] },
  { label: "Mature live data", values: [94.90, 100.00, 100.00] },
];
