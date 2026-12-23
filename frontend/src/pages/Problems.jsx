import { useState, useEffect, useRef, useCallback } from 'react';
import { Link } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { getAllProblems, searchProblems } from '../api/problems';
import './Problems.css';

export default function Problems() {
  const { API, user } = useAuth();
  const [problems, setProblems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [searchQuery, setSearchQuery] = useState('');
  const [searching, setSearching] = useState(false);
  const [searchLimited, setSearchLimited] = useState(false);
  const debounceRef = useRef(null);
  const retryUntilRef = useRef(0);
  const searchInputRef = useRef(null);
  const requestIdRef = useRef(0);
  const allProblemsRef = useRef([]);

  // Fetch ALL problems on mount (paginated)
  useEffect(() => {
    const fetchAllProblems = async () => {
      const PAGE_SIZE = 200;
      let skip = 0;
      let all = [];
      try {
        while (true) {
          const res = await getAllProblems(API, skip, PAGE_SIZE);
          const batch = res.data.results || [];
          all = all.concat(batch);
          if (batch.length < PAGE_SIZE) break;  // last page
          skip += PAGE_SIZE;
        }
        allProblemsRef.current = all;
        setProblems(all);
      } catch (err) {
        setError('Failed to load problems. Please try again.');
        console.error(err);
        // If we got partial data, still show it
        if (all.length > 0) {
          allProblemsRef.current = all;
          setProblems(all);
        }
      } finally {
        setLoading(false);
      }
    };
    fetchAllProblems();
  }, [API]);

  useEffect(() => () => {
    clearTimeout(debounceRef.current);
    requestIdRef.current++;
  }, []);

  // Client-side text filter fallback
  const filterLocally = useCallback((query) => {
    const q = query.toLowerCase();
    return allProblemsRef.current.filter((p) => {
      const titleMatch = p.title?.toLowerCase().includes(q);
      const slugMatch = p.slug?.toLowerCase().includes(q);
      const tagMatch = (p.tags || []).some((t) => t.toLowerCase().includes(q));
      const diffMatch = p.difficulty?.toLowerCase().includes(q);
      return titleMatch || slugMatch || tagMatch || diffMatch;
    });
  }, []);

  // Debounced search — tries semantic search first, falls back to local filter
  const handleSearch = useCallback((query) => {
    setSearchQuery(query);
    setSearchLimited(false);

    clearTimeout(debounceRef.current);
    const currentRequestId = ++requestIdRef.current;
    const term = query.trim();

    const limited = term.length >= 3 && Date.now() < retryUntilRef.current;
    if (term.length < 3 || limited) {
      setSearching(false);
      setSearchLimited(limited);
      setProblems(term ? filterLocally(term) : allProblemsRef.current);
      return;
    }

    setSearching(true);
    debounceRef.current = setTimeout(async () => {
      try {
        if (Date.now() < retryUntilRef.current) {
          setSearchLimited(true);
          setProblems(filterLocally(term));
          return;
        }

        const res = await searchProblems(API, term);
        if (currentRequestId === requestIdRef.current) {
          const results = res.data.results || [];
          if (results.length > 0) {
            setProblems(results);
          } else {
            // Semantic search returned nothing — try local filter
            setProblems(filterLocally(term));
          }
        }
      } catch (err) {
        if (err.response?.status === 429) {
          const retryAfter = Number(err.response.headers?.['retry-after']) || 60;
          retryUntilRef.current = Math.max(retryUntilRef.current, Date.now() + retryAfter * 1000);
          if (currentRequestId === requestIdRef.current) setSearchLimited(true);
        } else {
          console.error('Search failed:', err);
        }
        // Backend search failed — fall back to client-side filter
        if (currentRequestId === requestIdRef.current) {
          setProblems(filterLocally(term));
        }
      } finally {
        if (currentRequestId === requestIdRef.current) {
          setSearching(false);
        }
      }
    }, 400);
  }, [API, filterLocally]);

  const getDifficultyClass = (difficulty) => {
    switch (difficulty?.toLowerCase()) {
      case 'easy': return 'diff-easy';
      case 'medium': return 'diff-medium';
      case 'hard': return 'diff-hard';
      default: return '';
    }
  };

  const solvedSet = new Set(user?.solved_problems || []);
  const attemptedSet = new Set(user?.attempted_problems || []);

  const getStatus = (slug) => {
    if (solvedSet.has(slug)) return 'solved';
    if (attemptedSet.has(slug)) return 'attempted';
    return null;
  };

  return (
    <div className="workspace-page">
      <header className="page-heading">
        <h1 className="page-title">Problem Set</h1>
        <p className="page-description">Find a practice problem and open it in the coding assistant.</p>
      </header>

      {/* Semantic Search Bar */}
      <div className="search-bar-container">
        <div className="search-bar-wrapper">
          <svg aria-hidden="true" className="search-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <circle cx="11" cy="11" r="8"></circle>
            <line x1="21" y1="21" x2="16.65" y2="16.65"></line>
          </svg>
          <input
            ref={searchInputRef}
            type="text"
            className="search-input"
            aria-label="Search problems"
              placeholder="Search titles or topics"
              maxLength={256}
            value={searchQuery}
            disabled={loading}
            onChange={(e) => handleSearch(e.target.value)}
          />
          {searching && (
            <div className="search-spinner" aria-hidden="true"></div>
          )}
          {searchQuery && (
            <button
              className="search-clear-btn"
              onClick={() => {
                handleSearch('');
                searchInputRef.current?.focus();
              }}
              title="Clear search"
              aria-label="Clear search"
            >
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" width="14" height="14">
                <line x1="18" y1="6" x2="6" y2="18"></line>
                <line x1="6" y1="6" x2="18" y2="18"></line>
              </svg>
            </button>
          )}
        </div>
        {!loading && (
          <p className="search-hint" role="status">
            {searching
              ? 'Searching…'
                : `${problems.length} ${problems.length === 1 ? 'problem' : 'problems'}${searchQuery.trim() ? ' found' : ''}`}
              {searchLimited && ' · Search limit reached. Showing local matches.'}
          </p>
        )}
      </div>

      {error && (
        <div className="error-state" role="alert">
          <p>{error}</p>
        </div>
      )}

      <div className="problems-table-container">
        {loading ? (
          <div className="loading-state" role="status">
            <div className="spinner" aria-hidden="true"></div>
            <p>Loading problems...</p>
          </div>
        ) : (
          <table className="problems-table" aria-label="Practice problems" aria-busy={searching}>
            <thead>
              <tr>
                <th scope="col" className="status-col">Status</th>
                <th scope="col">Title</th>
                <th scope="col" className="difficulty-col">Difficulty</th>
                <th scope="col" className="acceptance-col">Acceptance</th>
              </tr>
            </thead>
            <tbody>
              {problems.length > 0 ? (
                problems.map((prob) => {
                  const status = getStatus(prob.slug);
                  return (
                    <tr
                      key={prob.slug || prob.title}
                      className="problem-row"
                    >
                      <td className="status-col">
                        {status === 'solved' && (
                          <span className="status-icon status-solved" role="img" aria-label="Solved" title="Solved">
                            <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" width="16" height="16"><polyline points="20 6 9 17 4 12"></polyline></svg>
                          </span>
                        )}
                        {status === 'attempted' && (
                          <span className="status-icon status-attempted" role="img" aria-label="Attempted" title="Attempted">
                            <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" width="16" height="16"><circle cx="12" cy="12" r="10"></circle><polyline points="12 6 12 12 16 14"></polyline></svg>
                          </span>
                        )}
                        {!status && <span className="status-icon" role="img" aria-label="Unattempted" title="Unattempted">—</span>}
                      </td>
                      <td>
                        <Link className="problem-title" to="/chat" state={{ problemContext: prob }}>
                          {prob.title}
                        </Link>
                      </td>
                      <td>
                        <span className={`diff-badge ${getDifficultyClass(prob.difficulty)}`}>
                          {prob.difficulty || 'Unknown'}
                        </span>
                      </td>
                      <td>
                        <span className="acceptance-rate">
                          {prob.acceptance_rate ? `${prob.acceptance_rate.toFixed(1)}%` : 'N/A'}
                        </span>
                      </td>
                    </tr>
                  );
                })
              ) : (
                <tr>
                  <td colSpan="4" className="problems-empty">
                    {searchQuery.trim() ? 'No matching problems found.' : 'No problems found.'}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
