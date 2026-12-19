import styles from './brand.module.css'

export function Brand({ compact = false }: { compact?: boolean }) {
  return <span className={styles.brand}>
    <svg aria-hidden="true" width="30" height="30" viewBox="0 0 32 32">
      <path fill="#3E5CC9" d="M2 27V7a2 2 0 0 1 2-2h3l9 10L25 5h3a2 2 0 0 1 2 2v20h-6V14l-8 9-8-9v13Z"/>
      <path fill="#7498FF" d="m7 5 9 10-4 3.5L2.6 5.6A2 2 0 0 1 4 5Z"/>
      <path fill="#2946A8" d="M24 14l6-7v20h-6Z"/>
    </svg>
    {!compact && 'Mantle'}
  </span>
}
