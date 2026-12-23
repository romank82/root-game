const strings = {
  ru: {
    empty: 'Сейчас доступных предложений нет.',
    label: 'Реклама', loading: 'Ищем доступную рекламу…', required: 'Обязательное предложение', optional: 'Добровольное предложение',
    reward: 'Награда за выполнение:', image: 'Посмотрите изображение указанное время.', video: 'Посмотрите видео до конца без перемотки.',
    linkRequired: 'Нужно открыть сайт рекламодателя.', start: 'Начать', skip: 'Пропустить', exit: 'Выйти',
    resume: 'Воспроизвести', pause: 'Пауза', open: 'Открыть сайт рекламодателя', clicked: 'Переход зарегистрирован',
    remaining: 'Осталось, сек.:', finish: 'Завершить', next: 'Продолжить', retry: 'Повторить',
    done: 'Предложение выполнено.', credited: 'Начислено:', error: 'Не удалось связаться с рекламным сервисом. Можно повторить запрос.',
    failed: 'Рекламный материал недоступен.', expired: 'Срок просмотра истёк. Награда не начислена.',
    popup: 'Не удалось открыть сайт. Разрешите всплывающие окна и попробуйте снова.',
    close: 'Закрыть рекламу',
  },
  en: {
    empty: 'There are no offers available right now.',
    label: 'Advertisement', loading: 'Looking for available ads…', required: 'Required offer', optional: 'Optional offer',
    reward: 'Completion reward:', image: 'View the image for the specified time.', video: 'Watch the video to the end without seeking.',
    linkRequired: 'You must open the advertiser’s website.', start: 'Start', skip: 'Skip', exit: 'Exit',
    resume: 'Play', pause: 'Pause', open: 'Open advertiser’s website', clicked: 'Click recorded',
    remaining: 'Seconds remaining:', finish: 'Complete', next: 'Continue', retry: 'Retry',
    done: 'Offer completed.', credited: 'Credited:', error: 'Could not reach the ad service. You can retry the request.',
    failed: 'The ad material is unavailable.', expired: 'This viewing session has expired. No reward was credited.',
    popup: 'Could not open the website. Allow pop-ups and retry.',
    close: 'Close ad',
  },
  zh: {
    empty: '当前暂无可用广告。',
    label: '广告', loading: '正在查找可用广告…', required: '必选广告', optional: '自愿观看',
    reward: '完成奖励：', image: '请按规定时长查看图片。', video: '请完整播放视频，不要快进。',
    linkRequired: '需要打开广告主的网站。', start: '开始', skip: '跳过', exit: '退出',
    resume: '播放', pause: '暂停', open: '打开广告主网站', clicked: '已记录跳转',
    remaining: '剩余秒数：', finish: '完成', next: '继续', retry: '重试',
    done: '已完成。', credited: '已到账：', error: '无法连接广告服务，可以重试。',
    failed: '无法加载广告素材。', expired: '观看会话已过期，未发放奖励。',
    popup: '无法打开网站。请允许弹出窗口后重试。',
    close: '关闭广告',
  },
}

export function adLanguage(language: string) {
  const code = language.split(/[-_]/)[0]?.toLowerCase()
  return code === 'en' || code === 'zh' ? code : 'ru'
}

export function adStrings(language: string) {
  return strings[adLanguage(language)]
}
