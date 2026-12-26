#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "orchard-predict.h"
#include "orchard-emoji.h"

static void
push_word(struct orchard_predict *p, const char *s, bool first_shift, bool capslock)
{
	for (size_t i = 0; s[i]; i++)
		orchard_predict_push_char(p, s[i], first_shift && i == 0, capslock);
}

static void
test_predict(void)
{
	struct orchard_predict p;
	orchard_predict_reset(&p);
	assert(!orchard_predict_active(&p));

	/* Frequency-ordered prefix matching (contractions prioritised first) */
	push_word(&p, "th", false, false);
	assert(orchard_predict_active(&p));
	assert(p.count == 3);
	assert(strcmp(p.cands[0], "that's") == 0);

	/* Exact match promoted when typed in full */
	orchard_predict_reset(&p);
	push_word(&p, "the", false, false);
	assert(orchard_predict_active(&p));
	assert(strcmp(p.cands[0], "the") == 0);

	/* Contraction expansion without typing apostrophe */
	orchard_predict_reset(&p);
	push_word(&p, "dont", false, false);
	assert(orchard_predict_active(&p));
	assert(strcmp(p.cands[0], "don't") == 0);

	orchard_predict_reset(&p);
	push_word(&p, "im", false, false);
	assert(orchard_predict_active(&p));
	assert(strcmp(p.cands[0], "I'm") == 0);

	/* Title-case preservation */
	orchard_predict_reset(&p);
	push_word(&p, "the", true, false);
	assert(strcmp(p.cands[0], "The") == 0);

	/* ALL-CAPS preservation under CapsLock */
	orchard_predict_reset(&p);
	push_word(&p, "the", false, true);
	assert(strcmp(p.cands[0], "THE") == 0);

	/* Backspace narrows back and clears on empty */
	orchard_predict_reset(&p);
	push_word(&p, "the", false, false);
	orchard_predict_backspace(&p);
	assert(p.len == 2 && strcmp(p.word, "th") == 0);
	orchard_predict_backspace(&p);
	orchard_predict_backspace(&p);
	assert(!orchard_predict_active(&p));

	/* Keycode <-> ASCII roundtrip */
	for (char c = 'a'; c <= 'z'; c++) {
		bool shift = true;
		uint32_t code = orchard_predict_ascii_to_keycode(c, &shift);
		assert(code != 0 && !shift);
		assert(orchard_predict_keycode_to_ascii(code) == c);
	}
	bool shift = false;
	assert(orchard_predict_ascii_to_keycode('A', &shift) == KEY_A && shift);
	assert(orchard_predict_ascii_to_keycode('\'', &shift) == KEY_APOSTROPHE && !shift);
}

static void
test_emoji(void)
{
	/* Verify all 280 default entries have unique, non-zero codepoints */
	for (int i = 0; i < ORCHARD_EMOJI_TOTAL; i++) {
		assert(orchard_emoji_defaults[i].utf8 != NULL);
		assert(orchard_emoji_defaults[i].code != 0);
		for (int j = i + 1; j < ORCHARD_EMOJI_TOTAL; j++)
			assert(orchard_emoji_defaults[i].code != orchard_emoji_defaults[j].code);
	}

	struct orchard_emoji e;
	orchard_emoji_init(&e);
	assert(e.page == 0);
	assert(strcmp(e.page_label, "1/8") == 0);
	assert(e.pool[0].code == orchard_emoji_defaults[0].code);

	/* Pick an emoji from the last page and tap it 3 times */
	uint32_t rocket = orchard_emoji_defaults[ORCHARD_EMOJI_TOTAL - 1].code;
	orchard_emoji_record(&e, rocket);
	orchard_emoji_record(&e, rocket);
	orchard_emoji_record(&e, rocket);
	assert(e.dirty);

	/* Re-sorting promotes it to slot 0 (Page 1) */
	orchard_emoji_sort(&e);
	assert(!e.dirty);
	assert(e.pool[0].code == rocket);
	assert(e.pool[0].freq == 3);

	/* Persistence across fresh init (uses XDG_STATE_HOME from caller) */
	struct orchard_emoji e2;
	orchard_emoji_init(&e2);
	assert(e2.pool[0].code == rocket);
	assert(e2.pool[0].freq == 3);
}

int
main(void)
{
	test_predict();
	test_emoji();
	puts("Predict & Emoji: dictionary, contractions, casing, adaptive 280-emoji sort & persistence OK");
	return 0;
}
