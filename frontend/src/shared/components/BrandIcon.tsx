export function BrandIcon({ className }: { className?: string }) {
  return <img
    className={className ? `brand-icon ${className}` : 'brand-icon'}
    src="/vibeeval-icon.png"
    alt=""
    aria-hidden="true"
    width="28"
    height="28"
    draggable="false"
  />
}
