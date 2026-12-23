import { useState, useEffect } from 'react';
import { Link } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { getAllProblems } from '../api/problems';
import './Dashboard.css';

export default function Dashboard() {
  const { user, API } = useAuth();
  const [problems, setProblems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [catalogError, setCatalogError] = useState(false);

  useEffect(() => {
    const fetchProblems = async () => {
      try {
        const res = await getAllProblems(API);
        setProblems(res.data.results || []);
      } catch (err) {
        console.error('Failed to fetch problems', err);
        setCatalogError(true);
      } finally {
        setLoading(false);
      }
    };
    fetchProblems();
  }, [API]);

  // Derived stats
  const solvedSet = new Set(user?.solved_problems || []);
  const attemptedSet = new Set(user?.attempted_problems || []);

  const totalSolved = solvedSet.size;
  const totalAttempted = attemptedSet.size;
  const solveRate = totalAttempted > 0 ? Math.round((totalSolved / totalAttempted) * 100) : 0;

  // Difficulty breakdown logic
  const diffStats = {
    Easy: { solved: 0, total: 0 },
    Medium: { solved: 0, total: 0 },
    Hard: { solved: 0, total: 0 }
  };

  problems.forEach(p => {
    const diff = p.difficulty || 'Medium';
    if (diffStats[diff]) {
      diffStats[diff].total += 1;
      if (solvedSet.has(p.slug)) {
        diffStats[diff].solved += 1;
      }
    }
  });

  const recentActivity = [...(user?.solved_problems || [])].reverse().slice(0, 5);

  return (
    <div className="workspace-page">
      <header className="dashboard-header">
        <div className="dashboard-intro">
          <div className="dashboard-label">Dashboard</div>
          <h1 className="page-title">Welcome back, {user?.username || 'Coder'}!</h1>
          <p className="page-description">Track your progress and pick your next coding challenge.</p>
        </div>
        <Link to="/problems" className="dashboard-cta">
          Browse problems
          <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <path d="M4 12h15m-6-6 6 6-6 6" />
          </svg>
        </Link>
      </header>

      <section className="stats-grid" aria-label="Practice statistics">
        <div className="stat-card green">
          <div className="stat-header">
            <span className="stat-label">Solved</span>
            <svg aria-hidden="true" className="stat-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"></path>
              <polyline points="22 4 12 14.01 9 11.01"></polyline>
            </svg>
          </div>
          <div className="stat-value">{totalSolved}</div>
        </div>

        <div className="stat-card orange">
          <div className="stat-header">
            <span className="stat-label">Attempted</span>
            <svg aria-hidden="true" className="stat-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <circle cx="12" cy="12" r="9" />
              <path d="M12 7v5l3 2" />
            </svg>
          </div>
          <div className="stat-value">{totalAttempted}</div>
        </div>

        <div className="stat-card blue">
          <div className="stat-header">
            <span className="stat-label">Solve Rate</span>
            <svg aria-hidden="true" className="stat-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <line x1="18" y1="20" x2="18" y2="10"></line>
              <line x1="12" y1="20" x2="12" y2="4"></line>
              <line x1="6" y1="20" x2="6" y2="14"></line>
            </svg>
          </div>
          <div className="stat-value">{solveRate}%</div>
        </div>
      </section>

      <div className="dashboard-row">
        {/* Difficulty Breakdown */}
        <section className="dashboard-panel">
          <h2 className="panel-title">Difficulty Breakdown</h2>
          {loading ? (
            <p className="activity-empty" role="status">Loading problem breakdown…</p>
          ) : catalogError ? (
            <p className="activity-empty" role="status">Difficulty breakdown is unavailable.</p>
          ) : (
            <>
              <div className="difficulty-list">
                {Object.entries(diffStats).map(([difficulty, { solved, total }]) => {
                  const percent = total > 0 ? (solved / total) * 100 : 0;
                  const tone = difficulty.toLowerCase();
                  return (
                    <div key={difficulty} className="diff-item">
                      <div className="diff-header">
                        <span className={`diff-label ${tone}`}>{difficulty}</span>
                        <div className="diff-stats">
                          <span>{solved}</span> / {total || '—'}
                        </div>
                      </div>
                      <div className="progress-track" aria-hidden="true">
                        <div className={`progress-fill ${tone}`} style={{ width: `${percent}%` }} />
                      </div>
                    </div>
                  );
                })}
              </div>
              <p className="panel-note">Based on the first {problems.length} problems in the catalog.</p>
            </>
          )}
        </section>

        {/* Recent Activity */}
        <section className="dashboard-panel">
          <h2 className="panel-title">Recent Solves</h2>
          {recentActivity.length > 0 ? (
            <div className="activity-list">
              {recentActivity.map((slug, idx) => (
                <div key={idx} className="activity-item">
                  <div className="activity-icon" aria-hidden="true">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                      <polyline points="20 6 9 17 4 12"></polyline>
                    </svg>
                  </div>
                  <div className="activity-details">
                    <span className="activity-title">
                      {slug.split('-').map(word => word.charAt(0).toUpperCase() + word.slice(1)).join(' ')}
                    </span>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div className="activity-empty">
              Your solved problems will appear here.
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
