import { Link } from "react-router-dom";

export default function NotFound() {
  return (
    <div className="nfx dsx-enter">
      <div className="nfx-code dsx-num">404</div>
      <div className="nfx-title">这个页面不存在</div>
      <div className="nfx-desc">链接可能过期了，或者这个板块已经搬家。</div>
      <div className="nfx-act">
        <Link to="/" className="dsx-btn primary">回到首页</Link>
        <Link to="/console" className="dsx-btn">打开任务台</Link>
      </div>
    </div>
  );
}
