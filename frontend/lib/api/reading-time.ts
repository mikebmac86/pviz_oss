// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Calculate reading time for blog posts
 * @param content - Raw markdown/MDX content
 * @returns Reading time in minutes
 */
export function calculateReadingTime(content: string): number {
  const wordCount = content.split(/\s+/).length;
  return Math.ceil(wordCount / 200);
}

/**
 * Format reading time as string
 * @param content - Raw markdown/MDX content  
 * @returns Formatted string like "5 min read"
 */
export function formatReadingTime(content: string): string {
  const minutes = calculateReadingTime(content);
  return `${minutes} min read`;
}