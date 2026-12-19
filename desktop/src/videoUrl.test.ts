import { it, expect } from 'vitest'
import { videoUrl } from './videoUrl'
it('补全裸域名，保留分享短链、子域名和查询参数', () => {
  expect(videoUrl(' bilibili.com/video/BV123?p=3&t=50 ')).toBe(
    'https://www.bilibili.com/video/BV123?p=3&t=50',
  )
  expect(videoUrl('www.youtube.com/watch?v=X')).toBe('https://www.youtube.com/watch?v=X')
  expect(videoUrl('//b23.tv/xyz')).toBe('https://b23.tv/xyz')
  expect(videoUrl('m.example.com/v')).toBe('https://m.example.com/v')
  expect(videoUrl('http://cdn.example.com/v?key=a%2Bb')).toBe('http://cdn.example.com/v?key=a%2Bb')
  for (const invalid of [
    '',
    'https://',
    '无效链接',
    'file:///foo.mp4',
    'javascript:alert(1)',
    'data:text/html,example.com',
    'user@video.com',
    'bad host.com',
  ])
    expect(videoUrl(invalid)).toBe('')
})
