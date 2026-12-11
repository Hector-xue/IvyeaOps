/**
 * Ivyea 的 Logo。所有「这是我们的品牌标」的地方都用它，不直接写 <img src="/ivyea-logo.png">。
 *
 * 为什么包一层：Logo 是一张绿色渐变的位图，放在蓝 / 紫 / 橙 / 红主题和朱墨里很跳（2026-12-10 用户：
 * 「logo 和一些主题不搭的时候，有解决方案吗」）。外面这层 span 在需要时按 Logo 自己的形状做蒙版、
 * 用主题给的颜色重新上色（styles/brand-logo.css，主题在 lib/themes 的 ThemeDef.logo 里声明），里面的
 * <img> 照常负责尺寸、无障碍文字和「品牌原色」时的显示 —— 所以各处原有的尺寸类名放在 img 上照旧生效。
 *
 * 不用于「这是哪一家智能体」的品牌标（agents/ 里的 IvyeaLogo 和 Claude / Codex 的 logo 并列，要保持原样）。
 */
export default function BrandLogo({ className, alt = "", draggable = false }: {
  className?: string;
  alt?: string;
  draggable?: boolean;
}) {
  return (
    <span className="brand-logo">
      <img src="/ivyea-logo.png" alt={alt} className={className} draggable={draggable} />
    </span>
  );
}
