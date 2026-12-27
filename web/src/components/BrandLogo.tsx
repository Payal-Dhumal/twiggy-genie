export function BrandLogo({ size = "md" }: { size?: "sm" | "md" | "lg" }) {
  const sizeCls =
    size === "lg" ? "text-2xl" : size === "sm" ? "text-base" : "text-lg";
  return (
    <span
      className={`inline-flex items-baseline select-none leading-normal tracking-[-0.02em] ${sizeCls}`}
      aria-label="Twiggy Genie"
    >
      <span className="font-bold text-slate-900 dark:text-white transition-colors duration-300">twiggy</span>
      <span className="logo-dot-pulse font-bold text-[#ea580c] dark:text-violet-400 transition-colors duration-300">.</span>
      <span className="logo-genie-shimmer font-medium">genie</span>
    </span>
  );
}
