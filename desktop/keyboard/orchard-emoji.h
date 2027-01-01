#ifndef ORCHARD_EMOJI_H
#define ORCHARD_EMOJI_H

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

#define ORCHARD_EMOJI_PER_PAGE 35
#define ORCHARD_EMOJI_PAGES 8
#define ORCHARD_EMOJI_TOTAL (ORCHARD_EMOJI_PER_PAGE * ORCHARD_EMOJI_PAGES)

struct orchard_emoji_entry {
	const char *utf8;
	uint32_t code;
	uint32_t freq;
	uint32_t default_rank;
};

struct orchard_emoji {
	struct orchard_emoji_entry pool[ORCHARD_EMOJI_TOTAL];
	int page;
	bool dirty;
	bool loaded;
	char page_label[16];
};

static const struct {
	const char *utf8;
	uint32_t code;
} orchard_emoji_defaults[ORCHARD_EMOJI_TOTAL] = {
	{"😂", 0x1f602}, {"❤", 0x2764}, {"🤣", 0x1f923}, {"👍", 0x1f44d}, {"😭", 0x1f62d},
	{"🙏", 0x1f64f}, {"😍", 0x1f60d}, {"🥰", 0x1f970}, {"😊", 0x1f60a}, {"🔥", 0x1f525},
	{"😀", 0x1f600}, {"😁", 0x1f601}, {"😅", 0x1f605}, {"😉", 0x1f609}, {"😎", 0x1f60e},
	{"😘", 0x1f618}, {"🤔", 0x1f914}, {"🙂", 0x1f642}, {"😢", 0x1f622}, {"🥺", 0x1f97a},
	{"😮", 0x1f62e}, {"😳", 0x1f633}, {"😴", 0x1f634}, {"😠", 0x1f620}, {"🥳", 0x1f973},
	{"🤯", 0x1f92f}, {"😱", 0x1f631}, {"😏", 0x1f60f}, {"👋", 0x1f44b}, {"👌", 0x1f44c},
	{"👏", 0x1f44f}, {"🙌", 0x1f64c}, {"🤝", 0x1f91d}, {"💪", 0x1f4aa}, {"🎉", 0x1f389},
	{"😃", 0x1f603}, {"😄", 0x1f604}, {"😆", 0x1f606}, {"😇", 0x1f607}, {"😈", 0x1f608},
	{"😋", 0x1f60b}, {"😌", 0x1f60c}, {"😐", 0x1f610}, {"😑", 0x1f611}, {"😒", 0x1f612},
	{"😓", 0x1f613}, {"😔", 0x1f614}, {"😕", 0x1f615}, {"😖", 0x1f616}, {"😗", 0x1f617},
	{"😙", 0x1f619}, {"😚", 0x1f61a}, {"😛", 0x1f61b}, {"😜", 0x1f61c}, {"😝", 0x1f61d},
	{"😞", 0x1f61e}, {"😟", 0x1f61f}, {"😡", 0x1f621}, {"😣", 0x1f623}, {"😤", 0x1f624},
	{"😥", 0x1f625}, {"😦", 0x1f626}, {"😧", 0x1f627}, {"😨", 0x1f628}, {"😩", 0x1f629},
	{"😪", 0x1f62a}, {"😫", 0x1f62b}, {"😬", 0x1f62c}, {"😯", 0x1f62f}, {"😰", 0x1f630},
	{"😲", 0x1f632}, {"😵", 0x1f635}, {"😶", 0x1f636}, {"😷", 0x1f637}, {"🙁", 0x1f641},
	{"🙃", 0x1f643}, {"🙄", 0x1f644}, {"🤐", 0x1f910}, {"🤑", 0x1f911}, {"🤒", 0x1f912},
	{"🤓", 0x1f913}, {"🤕", 0x1f915}, {"🤗", 0x1f917}, {"🤠", 0x1f920}, {"🤡", 0x1f921},
	{"🤢", 0x1f922}, {"🤤", 0x1f924}, {"🤥", 0x1f925}, {"🤧", 0x1f927}, {"🤨", 0x1f928},
	{"🤩", 0x1f929}, {"🤪", 0x1f92a}, {"🤫", 0x1f92b}, {"🤬", 0x1f92c}, {"🤭", 0x1f92d},
	{"🤮", 0x1f92e}, {"🥱", 0x1f971}, {"🥲", 0x1f972}, {"🥴", 0x1f974}, {"🥵", 0x1f975},
	{"🥶", 0x1f976}, {"🥸", 0x1f978}, {"🫠", 0x1fae0}, {"🫡", 0x1fae1}, {"🫣", 0x1fae3},
	{"👎", 0x1f44e}, {"👊", 0x1f44a}, {"👆", 0x1f446}, {"👇", 0x1f447}, {"👈", 0x1f448},
	{"👉", 0x1f449}, {"👐", 0x1f450}, {"✊", 0x270a}, {"✋", 0x270b}, {"✌", 0x270c},
	{"🤘", 0x1f918}, {"🤙", 0x1f919}, {"🤚", 0x1f91a}, {"🤛", 0x1f91b}, {"🤜", 0x1f91c},
	{"🤞", 0x1f91e}, {"🤟", 0x1f91f}, {"🤌", 0x1f90c}, {"🤏", 0x1f90f}, {"🫶", 0x1faf6},
	{"💔", 0x1f494}, {"💕", 0x1f495}, {"💖", 0x1f496}, {"💗", 0x1f497}, {"💘", 0x1f498},
	{"💙", 0x1f499}, {"💚", 0x1f49a}, {"💛", 0x1f49b}, {"💜", 0x1f49c}, {"🖤", 0x1f5a4},
	{"🤍", 0x1f90d}, {"🤎", 0x1f90e}, {"💝", 0x1f49d}, {"💞", 0x1f49e}, {"💟", 0x1f49f},
	{"🐶", 0x1f436}, {"🐱", 0x1f431}, {"🐭", 0x1f42d}, {"🐰", 0x1f430}, {"🦊", 0x1f98a},
	{"🐻", 0x1f43b}, {"🐼", 0x1f43c}, {"🐨", 0x1f428}, {"🐯", 0x1f42f}, {"🦁", 0x1f981},
	{"🐮", 0x1f42e}, {"🐷", 0x1f437}, {"🐸", 0x1f438}, {"🐵", 0x1f435}, {"🙈", 0x1f648},
	{"🙉", 0x1f649}, {"🙊", 0x1f64a}, {"🐔", 0x1f414}, {"🐧", 0x1f427}, {"🐦", 0x1f426},
	{"🦅", 0x1f985}, {"🦉", 0x1f989}, {"🐝", 0x1f41d}, {"🦋", 0x1f98b}, {"🐢", 0x1f422},
	{"🐍", 0x1f40d}, {"🐳", 0x1f433}, {"🐬", 0x1f42c}, {"🦈", 0x1f988}, {"🌸", 0x1f338},
	{"🌹", 0x1f339}, {"🌻", 0x1f33b}, {"🌲", 0x1f332}, {"🌵", 0x1f335}, {"🍀", 0x1f340},
	{"☕", 0x2615}, {"🍺", 0x1f37a}, {"🍻", 0x1f37b}, {"🍷", 0x1f377}, {"🍸", 0x1f378},
	{"🍹", 0x1f379}, {"🥂", 0x1f942}, {"🥃", 0x1f943}, {"🍕", 0x1f355}, {"🍔", 0x1f354},
	{"🍟", 0x1f35f}, {"🌭", 0x1f32d}, {"🌮", 0x1f32e}, {"🌯", 0x1f32f}, {"🍝", 0x1f35d},
	{"🍜", 0x1f35c}, {"🍣", 0x1f363}, {"🍛", 0x1f35b}, {"🥗", 0x1f957}, {"🍗", 0x1f357},
	{"🥩", 0x1f969}, {"🥓", 0x1f953}, {"🍳", 0x1f373}, {"🥞", 0x1f95e}, {"🧇", 0x1f9c7},
	{"🍞", 0x1f35e}, {"🥐", 0x1f950}, {"🥨", 0x1f968}, {"🍩", 0x1f369}, {"🍪", 0x1f36a},
	{"🎂", 0x1f382}, {"🍰", 0x1f370}, {"🍫", 0x1f36b}, {"🍦", 0x1f366}, {"🍎", 0x1f34e},
	{"☀", 0x2600}, {"🌙", 0x1f319}, {"⭐", 0x2b50}, {"🌟", 0x1f31f}, {"⚡", 0x26a1},
	{"🌈", 0x1f308}, {"☁", 0x2601}, {"🌧", 0x1f327}, {"❄", 0x2744}, {"🌊", 0x1f30a},
	{"🚗", 0x1f697}, {"🚙", 0x1f699}, {"🏍", 0x1f3cd}, {"🚲", 0x1f6b2}, {"🚌", 0x1f68c},
	{"🚆", 0x1f686}, {"✈", 0x2708}, {"🚀", 0x1f680}, {"🚢", 0x1f6a2}, {"🏠", 0x1f3e0},
	{"🏖", 0x1f3d6}, {"🏔", 0x1f3d4}, {"🏕", 0x1f3d5}, {"⚽", 0x26bd}, {"🏀", 0x1f3c0},
	{"🏈", 0x1f3c8}, {"🎾", 0x1f3be}, {"🎮", 0x1f3ae}, {"🎵", 0x1f3b5}, {"🎶", 0x1f3b6},
	{"🎬", 0x1f3ac}, {"📱", 0x1f4f1}, {"💻", 0x1f4bb}, {"📷", 0x1f4f7}, {"🎧", 0x1f3a7},
	{"✨", 0x2728}, {"💯", 0x1f4af}, {"✅", 0x2705}, {"❌", 0x274c}, {"❗", 0x2757},
	{"❓", 0x2753}, {"👀", 0x1f440}, {"💀", 0x1f480}, {"👻", 0x1f47b}, {"🤖", 0x1f916},
	{"👽", 0x1f47d}, {"💩", 0x1f4a9}, {"🎁", 0x1f381}, {"🎄", 0x1f384}, {"🎅", 0x1f385},
	{"🎆", 0x1f386}, {"🎈", 0x1f388}, {"🎊", 0x1f38a}, {"🏆", 0x1f3c6}, {"🥇", 0x1f947},
	{"💰", 0x1f4b0}, {"💵", 0x1f4b5}, {"💳", 0x1f4b3}, {"💎", 0x1f48e}, {"🔑", 0x1f511},
	{"🔒", 0x1f512}, {"🔓", 0x1f513}, {"🔔", 0x1f514}, {"📧", 0x1f4e7}, {"💬", 0x1f4ac},
	{"💭", 0x1f4ad}, {"📌", 0x1f4cc}, {"📎", 0x1f4ce}, {"🔧", 0x1f527}, {"🔨", 0x1f528},
};

static inline bool
orchard_emoji_state_path(char *buf, size_t sz)
{
	const char *xdg = getenv("XDG_STATE_HOME");
	const char *home = getenv("HOME");
	char dir[460];
	if (xdg && *xdg) {
		snprintf(dir, sizeof(dir), "%s/omarchy", xdg);
	} else if (home && *home) {
		snprintf(dir, sizeof(dir), "%s/.local/state", home);
		mkdir(dir, 0755);
		snprintf(dir, sizeof(dir), "%s/.local/state/omarchy", home);
	} else {
		return false;
	}
	mkdir(dir, 0755);
	int n = snprintf(buf, sz, "%s/keyboard-emoji-freq", dir);
	return n > 0 && (size_t)n < sz;
}

static inline int
orchard_emoji_cmp(const void *a, const void *b)
{
	const struct orchard_emoji_entry *ea = a;
	const struct orchard_emoji_entry *eb = b;
	if (ea->freq != eb->freq)
		return (eb->freq > ea->freq) ? 1 : -1;
	return (ea->default_rank > eb->default_rank) ? 1 :
	       (ea->default_rank < eb->default_rank) ? -1 : 0;
}

static inline void
orchard_emoji_sort(struct orchard_emoji *e)
{
	qsort(e->pool, ORCHARD_EMOJI_TOTAL, sizeof(e->pool[0]), orchard_emoji_cmp);
	e->dirty = false;
}

static inline void
orchard_emoji_init(struct orchard_emoji *e)
{
	e->page = 0;
	e->dirty = false;
	e->loaded = true;
	snprintf(e->page_label, sizeof(e->page_label), "1/%d", ORCHARD_EMOJI_PAGES);
	for (int i = 0; i < ORCHARD_EMOJI_TOTAL; i++) {
		e->pool[i].utf8 = orchard_emoji_defaults[i].utf8;
		e->pool[i].code = orchard_emoji_defaults[i].code;
		e->pool[i].freq = 0;
		e->pool[i].default_rank = (uint32_t)i;
	}
	char path[512];
	if (!orchard_emoji_state_path(path, sizeof(path)))
		return;
	FILE *f = fopen(path, "r");
	if (!f)
		return;
	unsigned int code = 0, freq = 0;
	while (fscanf(f, "%x %u", &code, &freq) == 2) {
		for (int i = 0; i < ORCHARD_EMOJI_TOTAL; i++) {
			if (e->pool[i].code == code) {
				e->pool[i].freq = freq;
				break;
			}
		}
	}
	fclose(f);
	orchard_emoji_sort(e);
}

static inline void
orchard_emoji_save(const struct orchard_emoji *e)
{
	char path[512], tmp[528];
	if (!orchard_emoji_state_path(path, sizeof(path)))
		return;
	snprintf(tmp, sizeof(tmp), "%s.tmp", path);
	FILE *f = fopen(tmp, "w");
	if (!f)
		return;
	for (int i = 0; i < ORCHARD_EMOJI_TOTAL; i++) {
		if (e->pool[i].freq > 0)
			fprintf(f, "%x %u\n", e->pool[i].code, e->pool[i].freq);
	}
	fclose(f);
	rename(tmp, path);
}

static inline void
orchard_emoji_record(struct orchard_emoji *e, uint32_t code)
{
	for (int i = 0; i < ORCHARD_EMOJI_TOTAL; i++) {
		if (e->pool[i].code == code) {
			if (e->pool[i].freq < 0xffffffffu)
				e->pool[i].freq++;
			e->dirty = true;
			orchard_emoji_save(e);
			return;
		}
	}
}

#endif
