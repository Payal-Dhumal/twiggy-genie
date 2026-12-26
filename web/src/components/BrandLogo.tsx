export function BrandLogo({ size = "md" }: { size?: "sm" | "md" | "lg" }) {
  const sizeCls =
    size === "lg" ? "text-2xl" : size === "sm" ? "text-base" : "text-lg";
  return (
    <span
      className={`inline-flex items-baseline select-none leading-none tracking-[-0.04em] ${sizeCls}`}
      aria-label="Twiggy Genie"
    >
      <span className="font-bold text-slate-900">twiggy</span>
      <span className="font-bold text-[#ea580c]">.</span>
      <span className="font-light text-slate-500">genie</span>
    </span>
  );
}
