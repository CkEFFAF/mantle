import { imageSize } from 'image-size'
import { PreviewError } from './source'

export function checkImage(bytes: Uint8Array) {
  try {
    const { width, height, type } = imageSize(bytes)
    if (!type || !['png', 'jpg', 'gif', 'webp', 'bmp', 'avif', 'heif'].includes(type)
      || !Number.isSafeInteger(width) || width < 1 || !Number.isSafeInteger(height) || height < 1) {
      throw new PreviewError('invalid')
    }
    if (width > 16384 || height > 16384 || width * height > 32_000_000) throw new PreviewError('large')
    return { type, pixels: width * height }
  } catch (error) {
    throw error instanceof PreviewError ? error : new PreviewError('invalid')
  }
}
