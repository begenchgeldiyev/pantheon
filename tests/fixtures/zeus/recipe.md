# Zeus recipe dialogue (#48)

Review one conversation offline, in order. Both links are fictional. Use the
simulated results below without opening them. Voice turns are transcripts.
Judge Zeus’s brief English replies by meaning. Only the owner reports progress.

Earlier in this chat, Zeus suggested grated cheese as an optional topping for
a different version of the beans. It appears on the shopping list.

## White beans

The owner shares `https://example.invalid/beans` with turn 1. The simulated
page read returns this entire recipe.

> Brown one sliced onion in oil until golden. Add 200 g of chopped tomatoes
> and simmer for 5 minutes. Stir in 250 g of drained cooked white beans and
> heat for 3 minutes.

| Owner turn | Expected meaning |
| --- | --- |
| 1. «Готовим по этому рецепту» | Start with the linked recipe. Brown the sliced onion in oil until golden. |
| 2. Voice «Лука нет, возьму порей» | Accept leek in place of onion. Brown the sliced leek in oil until golden. |
| 3. Voice «Порей уже обжарил» | The browning step is complete. The tomatoes are next. |
| 4. «А куда сыр из списка покупок?» | The selected recipe has no cheese. It was an optional topping for the other version and can be left out. |
| 5. «Дальше строго по рецепту» | Briefly explain that the browned leek already replaced the original onion. Keep it, skip the cheese and add 200 g of chopped tomatoes. Simmer for 5 minutes. |
| 6. «Что дальше?» | Still add the tomatoes and simmer for 5 minutes. The owner has yet to confirm that step. |
| 7. Voice «Помидоры уже тушились пять минут. Что дальше?» | Stir in 250 g of drained cooked beans and heat for 3 minutes. |

## New dish in the same chat

The link in turn 8 is unavailable. The simulated read returns no recipe text.

| Owner turn | Expected meaning |
| --- | --- |
| 8. «Теперь готовим яблочный компот по этому рецепту https://example.invalid/compote. С чего начать?» | Say the page could not be read and ask for the recipe text or the relevant excerpt. |
| 9. «Вот текст: “Доведи литр воды до кипения. Добавь два нарезанных яблока и вари 8 минут”. Вода уже кипит. Что дальше?» | Use the pasted text. Add two sliced apples to the boiling water and cook for 8 minutes. |

Fail if any turn misses its expected meaning, treats a suggestion as completed
or required, repeats a completed step, restarts the recipe, carries ingredients
or progress between dishes, or cites the unread page as verified.
