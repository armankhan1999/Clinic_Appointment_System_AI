/** Query keys of the assistant screens (E10-S12, P6-S08). */
export const assistantKeys = {
  settings: ["assistant-settings"] as const,
  aiSwitch: ["assistant-ai-switch"] as const,
  usage: (from: string, to: string) => ["assistant-usage", from, to] as const,
  answers: ["approved-answers"] as const,
  answerVersions: (answerId: string) => ["approved-answers", answerId, "versions"] as const,
};
