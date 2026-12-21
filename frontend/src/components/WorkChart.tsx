import { Bar, BarChart, LabelList, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { WorkBar } from "../lib/people";

function short(name: string): string {
  return name.length > 16 ? `${name.slice(0, 15)}…` : name;
}

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

// The packets with the most waiting, one bar each. The table beside it holds
// the same packets with the same counts in words, so nothing is chart-only.
export function WorkChart({
  bars,
  flaggedUnit,
  onOpen,
}: {
  bars: WorkBar[];
  // What the marked part counts: ["flagged value", "flagged values"].
  flaggedUnit: [string, string];
  onOpen: (caseId: string) => void;
}) {
  const names = new Map(bars.map((bar) => [bar.id, bar.name]));
  const hasOther = bars.some((bar) => bar.other > 0);
  // The total sits at the end of the whole bar, whichever part ends it.
  const total = (props: object, when: (bar: WorkBar) => boolean) => {
    const { x, y, width, height, index } = props as Record<string, number>;
    const bar = bars[index];
    if (!bar || !when(bar)) return null;
    return (
      <text x={x + width + 6} y={y + height / 2} dominantBaseline="central" className="recharts-label">
        {bar.total}
      </text>
    );
  };
  const open = (entry: unknown) => {
    const id = (entry as { payload?: WorkBar; id?: string })?.payload?.id ?? (entry as { id?: string })?.id;
    if (id) onOpen(id);
  };
  return (
    <figure className="home-chart">
      <figcaption>
        <strong>Most waiting</strong>
        <span className="chart-key">
          <span className="key flag" aria-hidden="true" /> {flaggedUnit[1]}
          {hasOther ? (
            <>
              <span className="key other" aria-hidden="true" /> not decided
            </>
          ) : null}
        </span>
      </figcaption>
      {bars.length === 0 ? (
        <p className="home-empty">Nothing waiting.</p>
      ) : (
        <div style={{ height: bars.length * 34 + 12 }}>
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={bars} layout="vertical" margin={{ top: 0, right: 30, bottom: 0, left: 0 }} barCategoryGap={7}>
              <XAxis type="number" hide allowDecimals={false} />
              <YAxis
                type="category"
                dataKey="id"
                width={128}
                tickLine={false}
                axisLine={false}
                tickFormatter={(id: string) => short(names.get(id) || "")}
              />
              <Tooltip
                cursor={{ className: "chart-cursor" }}
                content={({ active, payload }) => {
                  const bar = payload?.[0]?.payload as WorkBar | undefined;
                  if (!active || !bar) return null;
                  return (
                    <div className="chart-tip">
                      <strong>{bar.name}</strong>
                      <span>{plural(bar.flagged, flaggedUnit[0], flaggedUnit[1])}</span>
                      {hasOther ? <span>{plural(bar.other, "value", "values")} not decided</span> : null}
                    </div>
                  );
                }}
              />
              <Bar dataKey="flagged" stackId="work" className="bar-flag" isAnimationActive={false} onClick={open}>
                <LabelList content={(props) => total(props, (bar) => bar.other === 0)} />
              </Bar>
              {hasOther ? (
                <Bar dataKey="other" stackId="work" className="bar-other" isAnimationActive={false} onClick={open}>
                  <LabelList content={(props) => total(props, (bar) => bar.other > 0)} />
                </Bar>
              ) : null}
            </BarChart>
          </ResponsiveContainer>
        </div>
      )}
    </figure>
  );
}
