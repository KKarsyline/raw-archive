/**
 * RaSourcesCard — 可折叠的 Raw Archive 引用来源卡片（React 参考实现）
 *
 * 放在 assistant 消息气泡内部，回复内容下方。
 * 适配你自己的样式系统和组件库。
 */

import { useState } from "react";

interface RaSource {
  time: string;
  role: string;
  text: string;
}

export function RaSourcesCard({ sources }: { sources: RaSource[] }) {
  const [open, setOpen] = useState(false);

  if (!sources || sources.length === 0) return null;

  return (
    <div className={`ra-sources ${open ? "open" : ""}`}>
      <button
        type="button"
        className="ra-sources-toggle"
        onClick={() => setOpen((v) => !v)}
      >
        <span className="ra-sources-icon">{open ? "▼" : "▶"}</span>
        <span className="ra-sources-label">
          引用了 {sources.length} 条历史对话
        </span>
      </button>
      {open && (
        <div className="ra-sources-list">
          {sources.map((src, idx) => (
            <div key={idx} className="ra-source-card">
              <div className="ra-source-time">
                {src.role === "user" ? "👤" : "🤖"}{" "}
                {new Date(src.time).toLocaleString("zh-CN", {
                  month: "numeric",
                  day: "numeric",
                  hour: "2-digit",
                  minute: "2-digit",
                })}
              </div>
              <div className="ra-source-text">{src.text}</div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
