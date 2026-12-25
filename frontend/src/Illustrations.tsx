export function Harbor() {
  return (
    <svg
      className="harbor"
      viewBox="0 0 900 234"
      preserveAspectRatio="xMaxYMid slice"
      aria-hidden="true"
    >
      <defs>
        <linearGradient id="sky" x2="0" y2="1">
          <stop stopColor="#a8cbc6" />
          <stop offset=".74" stopColor="#fbebc9" />
        </linearGradient>
        <linearGradient id="water" x2="0" y2="1">
          <stop stopColor="#91b7af" />
          <stop offset="1" stopColor="#477e7e" />
        </linearGradient>
        <linearGradient id="mist">
          <stop stopColor="#f5f1e4" />
          <stop offset=".25" stopColor="#f5f1e4" stopOpacity=".97" />
          <stop offset=".52" stopColor="#f5f1e4" stopOpacity=".2" />
          <stop offset=".8" stopColor="#f5f1e4" stopOpacity="0" />
        </linearGradient>
        <filter id="grain">
          <feTurbulence
            type="fractalNoise"
            baseFrequency=".56"
            numOctaves="3"
            stitchTiles="stitch"
          />
        </filter>
        <g
          id="bird"
          fill="none"
          stroke="#294d50"
          strokeWidth="1.7"
          strokeLinecap="round"
        >
          <path d="M-11 0Q-5 -1 0 5 Q2 -1 11 -4" />
        </g>
        <g id="pine" fill="currentColor">
          <path d="M0 0l-2 -40 -7 6 6 -14 -5 3 6 -14 -4 3 6 -27 5 24 -3 -2 5 15 -4 -1 6 13 -8 -5L2 0Z" />
        </g>
      </defs>
      <path fill="url(#sky)" d="M0 0H900V234H0Z" />
      <circle cx="580" cy="92" r="40" fill="#ffdb97" />
      <circle cx="580" cy="92" r="35" fill="#ffd38b" />
      <g fill="#f9f1d6" opacity=".72">
        <path d="M368 56h95q-4 -8 -23 -6q-22 -13 -38 1zM555 69h95q-9 -7 -23 -5q-19 -8 -34 2zM723 31h145q-21 -6 -37 -5q-24 -14 -42 0z" />
        <path d="M338 82h205l-83 -2zM480 119h168l-83 -3z" />
      </g>
      <path
        fill="#95afa4"
        d="M135 140l105 -76 30 9 68 -15 56 32 33 -4 46 23 25 2 45 20 40 5 60 -12 38 -22 46 -2 117 -48 56 16v84H135Z"
      />
      <path
        fill="#729997"
        d="M250 153V81l89 22 40 -7 46 21 19 -3 40 16 68 14 52 1 75 -33 28 -1 79 -32 38 2 76 -27v103Z"
      />
      <path
        fill="#547e7b"
        d="M228 118l35 -18 18 4 79 25 33 1 32 13 75 8 13 10H216ZM616 155l62 -23 86 -20 51 -20 85 -20v89Z"
      />
      <path fill="url(#water)" d="M0 151H900V234H0Z" />
      <g strokeLinecap="round">
        {Array.from({ length: 163 }, (_, i) => {
          const x = ((i * 113) % 670) + 230,
            y = 154 + ((i * 17.5) % 83);
          return (
            <path
              key={i}
              d={`M` + x + " " + y + "h" + ((i * 37) % 62)}
              stroke={i % 4 ? "#f0f3d8" : "#174e56"}
              strokeWidth={(i % 3) + 0.45}
              opacity={0.12 + (i % 4) * 0.09}
            />
          );
        })}
        {Array.from({ length: 24 }, (_, i) => (
          <path
            key={i}
            d={
              "M" +
              (549 + ((i * 29) % 47)) +
              " " +
              (153 + i * 3) +
              "h" +
              (20 + ((i * 7) % 38))
            }
            stroke="#ffdc95"
            strokeWidth={1 + (i % 3)}
            opacity=".7"
          />
        ))}
      </g>
      <g transform="translate(500 170)">
        <path d="M-26 -2h47l-6 6h-33z" fill="#204c52" />
        <path d="M0 -43v42" stroke="#364342" />
        <path d="M-2 -39L-23 -5H-2Z" fill="#fff6db" />
        <path d="M3 -31L16 -6H3Z" fill="#e0a06b" />
        <path d="M-19 8l27 1 -15 2z" fill="#d9dec5" />
      </g>
      <g transform="translate(725 46)">
        <path d="M-15 90L-8 21H8L16 90Z" fill="#fdf4dc" />
        <path d="M2 21h6l8 69h-10z" fill="#9a9681" />
        <path fill="#be573c" d="M-10 42H10l1 14H-11Z" />
        <path
          d="M-11 21v-11H11v11M-15 22h30M-13 9L0 -1 13 9Z"
          stroke="#243e40"
          strokeWidth="2"
          fill="#b05038"
        />
        <path d="M-8 11h16v9h-16z" fill="#ffd78f" />
        <path
          d="M-2 10v10M4 10v10M0 0v-8M-14 15v6h28v-6"
          stroke="#2c4d4b"
          fill="none"
        />
        <path d="M-4 30h3v6h-3zM-5 63h4v8h-4zM-5 78h9v12h-9z" fill="#273f3c" />
        <path d="M12 90V78l14 -12 12 11v13Z" fill="#faf2cf" />
        <path d="M9 78l15 -14h25l15 14Z" fill="#ba6043" />
        <path d="M37 78h25v12H37Z" fill="#938870" />
        <path d="M22 81h6v9h-6z" fill="#2c4646" />
      </g>
      <path
        d="M621 162l27 -9 26 -15 35 -8 48 2 43 -16 100 -28v82Z"
        fill="#536a54"
      />
      <g color="#325957">
        {[0.58, 0.4, 0.52, 0.8, 0.62, 1, 0.83, 0.96, 1.3, 1.4].map((s, i) => (
          <use
            key={i}
            href="#pine"
            transform={
              "translate(" +
              (788 + i * 13) +
              " " +
              (149 - i * 3) +
              ") scale(" +
              s +
              ")"
            }
          />
        ))}
      </g>
      <path
        d="M650 166l39 -24 36 -3 42 8 40 -14 50 -27 43 -6v108l-151 -20Z"
        fill="#244e4e"
      />
      <path
        d="M605 167l42 -10 46 3 24 -5 18 10 68 -18 20 14 77 -27v76l-158 -24 -16 -8z"
        fill="#173e43"
      />
      <path
        d="M590 169l127 7 -18 4zM703 148l13 -7 26 4zM785 158l25 -9 -8 6zM664 165l14 -3 23 5z"
        fill="#8ca793"
      />
      <path d="M732 235l31 -26 33 -16 36 -3 41 -29 27 -8v82Z" fill="#12363d" />
      <g color="#143c3e">
        {[1.25, 0.87, 1.7, 1.15, 1.65, 1.3, 2.1, 2.9].map((s, i) => (
          <use
            key={i}
            href="#pine"
            transform={
              "translate(" +
              (809 + i * 14) +
              " " +
              (240 - i * 6) +
              ") scale(" +
              s +
              ")"
            }
          />
        ))}
      </g>
      <use href="#bird" transform="translate(464 54) rotate(-11)" />
      <use href="#bird" transform="translate(424 72) scale(.64)" />
      <use href="#bird" transform="translate(493 33) scale(.62) rotate(18)" />
      <path d="M0 0H900V234H0Z" fill="url(#mist)" />
      <path
        d="M0 0H900V234H0Z"
        filter="url(#grain)"
        opacity=".18"
        style={{ mixBlendMode: "multiply" }}
      />
    </svg>
  );
}

export function BookDrawing() {
  return (
    <svg width="154" viewBox="0 0 172 112" fill="none" aria-hidden="true">
      <ellipse cx="84" cy="96" rx="70" ry="6" fill="#e6ece3" />
      <g
        stroke="#3a7067"
        strokeLinejoin="round"
        strokeLinecap="round"
        strokeWidth="1.6"
      >
        <path
          d="M38 71Q16 62 19 32Q44 42 38 71ZM39 69Q24 43 49 23Q60 52 39 69Z"
          fill="#a5c5ae"
        />
        <path
          d="M34 78Q14 81 7 60Q27 58 34 78ZM130 70Q131 43 159 39Q154 63 130 70Z"
          fill="#8eb6a1"
        />
        <path d="M24 42l14 31 9 -38M148 48l-18 22" />
        <path d="M81 95L23 89l9 -39 52 10 49 -10 15 39 -59 6Z" fill="#407d71" />
        <path
          d="M84 92Q62 79 27 86l10 -40 47 11 45 -11 14 40Q111 79 84 92Z"
          fill="#e9e2cc"
        />
        <path
          d="M84 90Q69 76 32 81l9 -42Q69 37 84 51Q101 37 127 39l10 42Q103 76 84 90Z"
          fill="#fffdf8"
        />
        <path
          d="M84 51v39M47 51q16 -2 28 5M46 59q17 -2 28 5M44 67q10 -1 20 2M96 57q10 -6 25 -6M97 65l14 -3"
          opacity=".65"
        />
        <path
          d="M117 78l3 17 -6 -4 -4 5 -5 -17"
          fill="#d89851"
          stroke="#b88148"
        />
        <path
          d="M94 5q0 15 13 16 -13 1 -13 16 -2 -15 -14 -16 12 -1 14 -16Z"
          fill="#f0c385"
          stroke="#d7a35d"
        />
        <path d="M124 18v10m-5 -5h10M65 26v7m-3 -3.5h6" />
      </g>
    </svg>
  );
}
