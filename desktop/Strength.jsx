// Vector artwork stays crisp at fractional Windows display scales.
export default function Strength() {
  return (
    <svg aria-hidden="true" className="strength" viewBox="0 0 380 156">
      <defs>
        <linearGradient id="metal" x2="0" y2="1">
          {[
            "#423780",
            "#ede8ff",
            "#9998cc",
            "#353060",
            "#171334",
            "#7773aa",
          ].map((c, i) => (
            <stop key={c} offset={i / 5} stopColor={c} />
          ))}
        </linearGradient>
        <linearGradient id="edge" x2=".15" y2="1">
          {[
            "#4d3ca2",
            "#cabbff",
            "#8a71fb",
            "#6245df",
            "#342486",
            "#180e45",
            "#473199",
          ].map((c, i) => (
            <stop key={c} offset={i / 6} stopColor={c} />
          ))}
        </linearGradient>
        <linearGradient id="plate" x2=".8" y2="1">
          <stop stopColor="#aa9cfb" />
          <stop offset=".47" stopColor="#6444e3" />
          <stop offset="1" stopColor="#28196b" />
        </linearGradient>
        <linearGradient id="cap" x2=".5" y2="1">
          <stop stopColor="#f5ffdb" />
          <stop offset="1" stopColor="#bcf743" />
        </linearGradient>
        <pattern id="knurl" width="4" height="4" patternUnits="userSpaceOnUse">
          <path
            d="M0 0L4 4M4 0L0 4"
            stroke="#24146e"
            opacity=".55"
            strokeWidth=".65"
          />
        </pattern>
      </defs>
      <g
        transform="rotate(-26 200 80)"
        fill="none"
        stroke="#b5a5ff"
        strokeOpacity=".38"
      >
        {Array.from({ length: 13 }, (_, i) => (
          <rect
            key={i}
            x={65 - i * 9}
            y={20 - i * 9}
            width={400 + i * 18}
            height={108 + i * 18}
            rx={54 + i * 9}
          />
        ))}
      </g>
      <g transform="translate(225 77) rotate(-19)">
        <ellipse rx="106" ry="37" cy="32" opacity=".23" />
        <rect x="-90" width="180" y="-12" height="24" fill="url(#metal)" />
        <rect x="-40" y="-12" width="80" height="24" fill="url(#knurl)" />
        {[-102, -77, 53, 78].map((x, i) => {
          const h = i === 0 || i === 3 ? 45 : 55;
          return (
            <g key={x} transform={"translate(" + x + " 0)"}>
              <ellipse rx="25" ry={h} fill="url(#plate)" stroke="#b3a3ff" />
              <path
                d={`M0 -${h}h22a25 ${h} 0 0 1 0 ${2 * h}H0a25 ${h} 0 0 0 0 -${2 * h}`}
                fill="url(#edge)"
              />
              <ellipse
                cx="22"
                rx="25"
                ry={h}
                fill="url(#plate)"
                stroke="#ad99ff"
              />
              <ellipse
                cx="23"
                rx="21"
                ry={h - 5}
                fill="none"
                stroke="#2d1572"
              />
              <ellipse
                cx="23"
                rx="17"
                ry={h - 11}
                fill="none"
                stroke="#a692ff"
              />
              {i === 3 && (
                <>
                  <ellipse cx="24" rx="12" ry="23" fill="#312065" />
                  <ellipse cx="26" rx="10" ry="20" fill="url(#cap)" />
                  <ellipse cx="28" rx="5" ry="10" fill="#342766" />
                </>
              )}
            </g>
          );
        })}
        <rect x="-48" y="-12" width="96" height="24" fill="url(#metal)" />
        <rect x="-40" y="-12" width="80" height="24" fill="url(#knurl)" />
      </g>
      <path
        d="M78 29q0 13 12 13-12 0-12 13 0-13-12-13 12 0 12-13M344 97q0 9 9 9-9 0-9 9 0-9-9-9 9 0 9-9"
        fill="#ddff95"
      />
    </svg>
  );
}
