import { useEffect, useRef, useState } from 'react';
import { Outlet, Navigate, useLocation } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import Sidebar, { SidebarBrand } from './Sidebar';

export default function Layout() {
  const { token, loading } = useAuth();
  const location = useLocation();
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const menuRef = useRef(null);
  const contentRef = useRef(null);

  useEffect(() => {
    contentRef.current?.scrollTo(0, 0);
  }, [location.pathname]);

  useEffect(() => {
    const desktop = window.matchMedia('(min-width: 769px)');
    const closeOnDesktop = (event) => {
      if (event.matches) menuRef.current?.close();
    };
    desktop.addEventListener('change', closeOnDesktop);
    return () => desktop.removeEventListener('change', closeOnDesktop);
  }, []);

  const closeMenu = () => menuRef.current?.close();

  if (loading) {
    return <div className="app-loading" role="status">Loading workspace…</div>;
  }

  if (!token) {
    return <Navigate to="/login" state={{ from: location }} replace />;
  }

  return (
    <div className="app-shell">
      <div className="app-desktop-sidebar">
        <Sidebar />
      </div>
      <div className="app-main">
        <header className="mobile-header">
          <SidebarBrand />
          <button
            type="button"
            className="mobile-menu-btn"
            onClick={() => {
              menuRef.current.showModal();
              setSidebarOpen(true);
            }}
            aria-label="Open navigation"
            aria-controls="mobile-navigation"
            aria-expanded={sidebarOpen}
            aria-haspopup="dialog"
          >
            <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
              <path d="M4 6h16M4 12h16M4 18h16" />
            </svg>
          </button>
        </header>
        <main className="app-content" ref={contentRef}>
          <Outlet />
        </main>
      </div>
      <dialog
        ref={menuRef}
        id="mobile-navigation"
        className="mobile-navigation"
        aria-label="Workspace navigation"
        onClose={() => setSidebarOpen(false)}
        onClick={(event) => {
          if (event.target === event.currentTarget) closeMenu();
        }}
      >
        <div className="mobile-drawer">
          <Sidebar onClose={closeMenu} />
        </div>
      </dialog>
    </div>
  );
}
