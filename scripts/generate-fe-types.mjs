import fs from 'fs'
import path from 'path'

const root = process.cwd()
const src = path.join(root, 'shared', 'constants', 'repoTypes.json')
const dst = path.join(root, 'src', 'types', 'generated', 'repoTypes.ts')

const ensure = (p) => fs.mkdirSync(p, { recursive: true })

function main() {
  if (!fs.existsSync(src)) {
    console.error('Missing shared/constants/repoTypes.json')
    process.exit(1)
  }
  const data = JSON.parse(fs.readFileSync(src, 'utf8'))
  const arr = (data.repoTypes || []).map((v) => `'${v}'`)
  const union = arr.join(' | ')
  const arrayLiteral = arr.join(', ')
  const content = `// AUTO-GENERATED. Do not edit manually.\nexport type RepoType = ${union};\nexport const REPO_TYPES = [${arrayLiteral}] as const;\n`
  ensure(path.dirname(dst))
  fs.writeFileSync(dst, content, 'utf8')
  console.log('Generated', dst)
}

main()


