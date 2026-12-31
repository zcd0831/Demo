type Props = {
  className?: string;
};

/**
 * 小游戏工坊的内联 SVG 图形标志：圆角方块里一个可玩的“开始”三角。
 * 图形只做装饰，品牌名称由旁边的文字或页面标题提供。
 */
export function BrandMark({ className }: Props) {
  return (
    <svg
      className={className}
      viewBox="0 0 32 32"
      aria-hidden="true"
      focusable="false"
    >
      <rect x="1" y="1" width="30" height="30" rx="9" fill="currentColor" />
      <path
        d="M12.4 9.9c0-.8.9-1.3 1.6-.9l8.6 5.8c.6.4.6 1.3 0 1.7l-8.6 5.8c-.7.5-1.6 0-1.6-.8V9.9Z"
        fill="#ffffff"
      />
    </svg>
  );
}
