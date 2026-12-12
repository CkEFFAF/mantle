import type { PanelProps } from './contract'
import { currentRecord, Detail, RecordList } from './record-parts'
import styles from './panels.module.css'

export default function Records(props: PanelProps) {
  const row = currentRecord(props, 'records')
  return <div className={styles.page}>
    {row ? <Detail row={row}>
      <dl className={styles.fields}>
        {Object.entries(row.body).map(([field, value]) => <div key={field}>
          <dt>{field}</dt>
          <dd>{typeof value === 'string' ? value : JSON.stringify(value, null, 2)}</dd>
        </div>)}
      </dl>
    </Detail> : <RecordList />}
  </div>
}
