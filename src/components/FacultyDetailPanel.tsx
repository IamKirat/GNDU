import React from 'react'
import type { Faculty } from '../types'

interface FacultyDetailPanelProps {
  faculty: Faculty | null
  onClose: () => void
}

export const FacultyDetailPanel: React.FC<FacultyDetailPanelProps> = ({ faculty, onClose }) => {
  if (!faculty) return null

  const designation = faculty.designation.replace(/^Designation:\s*/i, '').trim()
  const interests = faculty.research_interests.replace(/^Areas of Interest:\s*/i, '').trim()

  return (
    <section id="panel" aria-label={`${faculty.name} faculty details`}>
      <div className="panel-head">
        <div className="faculty-panel-tag">Faculty</div>
        <button className="panel-close" type="button" onClick={onClose} aria-label="Close faculty details">
          &times;
        </button>
      </div>

      <div className="panel-body faculty-panel-body">
        {faculty.photo_url && (
          <img className="faculty-detail-photo" src={faculty.photo_url} alt={`Photo of ${faculty.name}`} />
        )}
        <div className="place-title-section">
          <h2 className="place-title">{faculty.name}</h2>
          {designation && <div className="faculty-designation-line">{designation}</div>}
          <div className="faculty-department-line">{faculty.department}</div>
        </div>

        {faculty.email && (
          <div className="faculty-detail-row">
            <span className="k">Email</span>
            <a href={`mailto:${faculty.email}`} className="faculty-email-link">{faculty.email}</a>
          </div>
        )}

        {interests && (
          <div className="faculty-research">
            <span className="k">Research interests</span>
            <p>{interests}</p>
          </div>
        )}
      </div>

      <div className="panel-foot">
        {faculty.resume_url && (
          <a href={faculty.resume_url} target="_blank" rel="noopener noreferrer" className="btn-primary faculty-resume-button">
            View resume ↗
          </a>
        )}
        {faculty.profile_url && (
          <a href={faculty.profile_url} target="_blank" rel="noopener noreferrer" className="btn-subtle link">
            GNDU profile ↗
          </a>
        )}
      </div>
    </section>
  )
}
