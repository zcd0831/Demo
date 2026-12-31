import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";

type Props = {
  onOpenWorkbench: () => void;
  onLogout: () => void;
};

type FocusTarget = "none" | "first" | "last";

const TRIGGER_ID = "home-user-menu-trigger";
const MENU_ID = "home-user-menu";

/**
 * 首页右上角的“我的”菜单：鼠标点击、键盘方向键打开与移动、点击外部或
 * Escape 关闭。菜单项本身就是按钮，Enter/Space 可直接选择。
 */
export function HomeUserMenu({ onOpenWorkbench, onLogout }: Props) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const pendingFocusRef = useRef<FocusTarget>("none");

  const menuItems = useCallback((): HTMLElement[] => {
    if (!menuRef.current) return [];
    return Array.from(
      menuRef.current.querySelectorAll<HTMLElement>('[role="menuitem"]'),
    );
  }, []);

  const focusItem = useCallback(
    (index: number) => {
      const items = menuItems();
      if (items.length === 0) return;
      const normalized = ((index % items.length) + items.length) % items.length;
      items[normalized].focus();
    },
    [menuItems],
  );

  const closeMenu = useCallback((restoreFocus = false) => {
    setOpen(false);
    if (restoreFocus) triggerRef.current?.focus();
  }, []);

  const openWithFocus = useCallback((target: FocusTarget) => {
    pendingFocusRef.current = target;
    setOpen(true);
  }, []);

  useEffect(() => {
    if (!open) return;
    const target = pendingFocusRef.current;
    pendingFocusRef.current = "none";
    if (target === "first") focusItem(0);
    if (target === "last") focusItem(-1);
  }, [open, focusItem]);

  useEffect(() => {
    if (!open) return;

    function handlePointerDown(event: PointerEvent) {
      if (!rootRef.current?.contains(event.target as Node)) closeMenu();
    }

    function handleDocumentKeyDown(event: globalThis.KeyboardEvent) {
      if (event.key !== "Escape") return;
      event.preventDefault();
      closeMenu(true);
    }

    document.addEventListener("pointerdown", handlePointerDown);
    document.addEventListener("keydown", handleDocumentKeyDown);
    return () => {
      document.removeEventListener("pointerdown", handlePointerDown);
      document.removeEventListener("keydown", handleDocumentKeyDown);
    };
  }, [open, closeMenu]);

  function handleKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const { key } = event;

    if (!open && (key === "Enter" || key === " ")) {
      // 让原生按钮点击负责打开菜单；这里只记下打开后把焦点交给第一项。
      pendingFocusRef.current = "first";
      return;
    }

    if (key === "Tab") {
      if (open) closeMenu();
      return;
    }

    if (key === "ArrowDown" || key === "ArrowUp") {
      event.preventDefault();
      if (!open) {
        openWithFocus(key === "ArrowDown" ? "first" : "last");
        return;
      }
      const items = menuItems();
      const currentIndex = items.indexOf(
        document.activeElement as HTMLElement,
      );
      if (currentIndex === -1) {
        focusItem(key === "ArrowDown" ? 0 : -1);
      } else {
        focusItem(currentIndex + (key === "ArrowDown" ? 1 : -1));
      }
      return;
    }

    if ((key === "Home" || key === "End") && open) {
      event.preventDefault();
      focusItem(key === "Home" ? 0 : -1);
    }
  }

  function handleTriggerClick() {
    if (open) {
      closeMenu();
      return;
    }
    setOpen(true);
  }

  function select(action: () => void) {
    closeMenu();
    action();
  }

  return (
    <div className="user-menu" ref={rootRef} onKeyDown={handleKeyDown}>
      <button
        id={TRIGGER_ID}
        ref={triggerRef}
        type="button"
        className="ghost-button user-menu-trigger"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={MENU_ID}
        onClick={handleTriggerClick}
      >
        我的
        <span className="user-menu-caret" aria-hidden="true">
          ▾
        </span>
      </button>
      {open ? (
        <div
          id={MENU_ID}
          ref={menuRef}
          className="user-menu-panel"
          role="menu"
          aria-labelledby={TRIGGER_ID}
        >
          <button
            type="button"
            role="menuitem"
            className="user-menu-item"
            onClick={() => select(onOpenWorkbench)}
          >
            工作台
          </button>
          <button
            type="button"
            role="menuitem"
            className="user-menu-item"
            onClick={() => select(onLogout)}
          >
            退出登录
          </button>
        </div>
      ) : null}
    </div>
  );
}
