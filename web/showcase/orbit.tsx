// A family of offset Bézier loops makes the ribbon twist at the crossover.
const threads = Array.from({ length: 46 }, (_, i) => {
  const t = i / 45;
  const x = 142 + 30 * t,
    y = 90 - 34 * t,
    h = 52 - 40 * t;
  return (
    <path
      key={i}
      d={`M0 ${h - 32} C${h} ${-y} ${x} ${-y - 22} ${x} 0 S${h} ${y} 0 ${32 - h} C${-h} ${-y} ${-x} ${-y - 22} ${-x} 0 S${-h} ${y} 0 ${h - 32}Z`}
    />
  );
});
export function Orbit({ busy }: { busy: boolean }) {
  return (
    <svg
      className={busy ? "orbit busy" : "orbit"}
      viewBox="-430 -155 860 310"
      aria-hidden="true"
    >
      <defs>
        <linearGradient id="wire" x1="0" x2="1" y1="0" y2=".22">
          {[1, 0.43, 1, 0.72, 0.25, 1].map((opacity, i) => (
            <stop
              key={i}
              offset={i / 5}
              stopColor="currentColor"
              stopOpacity={opacity}
            />
          ))}
        </linearGradient>
      </defs>
      {Array.from({ length: 100 }, (_, i) => (
        <circle
          className="dust"
          key={i}
          cx={Math.sin(i * 411) * 407}
          cy={Math.cos(i * 51) * 137}
          r={i % 8 === 0 ? 1.9 : 0.95}
          style={{ animationDelay: -i * 0.77 + "s" }}
        />
      ))}
      <g className="ribbon" fill="none" stroke="url(#wire)" strokeWidth=".95">
        {threads}
      </g>
      <path
        className="star"
        d="M153 -119 Q156 -83 187 -82 Q156 -80 153 -45 Q150 -80 119 -82 Q150 -83 153 -119"
        stroke="var(--paper)"
        strokeWidth="5"
        fill="currentColor"
      />
    </svg>
  );
}
