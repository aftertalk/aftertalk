// Postgres stores neither U+0000 nor half of a surrogate pair, in text or in jsonb. Speech and
// language models do return them now and then.

/** The text without what Postgres refuses: U+0000 is dropped, a lone surrogate becomes U+FFFD. */
export const storableText = (text: string): string => text.replaceAll('\0', '').toWellFormed();

export const isStorableText = (text: string): boolean => !text.includes('\0') && text.isWellFormed();
