// Quant Hydra — Minimalist S-Curved Dragon Emblem (SVG Component)
// Supports Light Mode (#0A0A0A on #FFFFFF) and Dark Mode (#F3F4F6 on #0B0E14)

export default function HydraLogo({
  size = 40,
  dark = false,
}: {
  size?: number;
  dark?: boolean;
}) {
  const fill = dark ? '#F3F4F6' : '#0A0A0A';
  const accent = dark ? '#0B0E14' : '#FFFFFF';
  const ring = dark ? '#2A2E39' : '#E5E7EB';

  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 64 64"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-label="Quant Hydra Logo"
    >
      <rect width="64" height="64" rx="14" fill={accent} />
      <rect x="0.75" y="0.75" width="62.5" height="62.5" rx="13.25" stroke={ring} strokeWidth="1.5" />
      <path
        d="M21.50 6.20 C28.00 8.20 34.50 9.60 41.20 10.60 C44.80 11.20 47.80 12.20 49.80 13.80 C47.20 14.80 44.50 15.00 41.50 14.90 L46.20 16.90 C43.20 18.40 39.40 18.20 36.80 17.60 C30.60 19.60 28.20 24.40 33.80 29.00 C39.60 33.80 46.80 38.40 44.60 46.80 C42.40 54.40 32.40 58.20 22.20 56.20 C15.60 54.80 11.20 50.40 10.40 43.40 C10.20 41.20 11.00 39.20 12.40 38.20 C13.40 42.60 17.20 49.40 24.60 50.80 C32.40 52.00 38.80 47.40 37.60 41.60 C36.20 35.80 27.40 33.20 21.60 32.80 C16.80 34.40 12.40 34.00 10.40 31.60 C13.40 29.80 15.40 28.00 16.00 26.20 C11.60 26.80 7.80 25.00 6.40 21.60 C10.20 20.60 13.40 19.20 15.20 17.60 C11.00 17.40 7.80 15.20 7.40 11.40 C12.80 13.00 19.60 13.80 26.20 13.60 C24.00 11.20 22.40 8.80 21.50 6.20 Z"
        fill={fill}
      />
      <path d="M37.80 12.60 L41.40 12.20 L39.40 13.80 Z" fill={accent} />
      <path
        d="M53.40 13.60 L54.40 16.50 L57.30 17.50 L54.40 18.50 L53.40 21.40 L52.40 18.50 L49.50 17.50 L52.40 16.50 Z"
        fill={fill}
      />
    </svg>
  );
}
