import { QrCode } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import "./project-links.css";

const accountQr = new URL("./wechat-official-account-qr.jpg", import.meta.url).href;

export default function ProjectLinks() {
  const [open, setOpen] = useState(false);
  const [failed, setFailed] = useState(false);
  const account = useRef<HTMLDivElement>(null);
  const id = useId();

  useEffect(() => {
    if (!open) return;
    account.current?.querySelector("figure")?.scrollIntoView({ block: "nearest" });
    const dismissOutside = (event: Event) => {
      if (!account.current?.contains(event.target as Node)) setOpen(false);
    };
    // AppDialog 在 document 捕获 Esc，先收起二维码，保留用户正在编辑的设置。
    const dismissKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.isComposing) return;
      event.stopPropagation();
      setOpen(false);
    };
    document.addEventListener("pointerdown", dismissOutside, true);
    document.addEventListener("focusin", dismissOutside);
    window.addEventListener("keydown", dismissKey, true);
    return () => {
      document.removeEventListener("pointerdown", dismissOutside, true);
      document.removeEventListener("focusin", dismissOutside);
      window.removeEventListener("keydown", dismissKey, true);
    };
  }, [open]);

  return (
    <footer className="hs-project-links" aria-label="IvyeaOps 项目链接">
      <a className="hs-project-link" href="https://ivyea.com/ops/" target="_blank" rel="noopener noreferrer">项目官网</a>
      <span aria-hidden="true">·</span>
      <a className="hs-project-link" href="https://github.com/Hector-xue/IvyeaOps" target="_blank" rel="noopener noreferrer">GitHub</a>
      <span aria-hidden="true">·</span>
      <div ref={account}>
        <button className="hs-project-link" type="button" aria-expanded={open} aria-controls={open ? id : undefined}
          onClick={() => { setFailed(false); setOpen(!open); }}>
          <QrCode size={14} aria-hidden="true" />公众号
        </button>
        {open && (
          <figure id={id} className="hs-account-qr">
            {failed ? <figcaption role="alert">二维码加载失败，请重新打开</figcaption> : <>
              <img src={accountQr} width="172" height="172" alt="Ivyea 微信公众号二维码"
                onError={() => setFailed(true)} />
              <figcaption>微信扫一扫</figcaption>
            </>}
          </figure>
        )}
      </div>
    </footer>
  );
}
